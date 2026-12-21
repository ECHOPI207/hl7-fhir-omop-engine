"""Load the OMOP CDM v5.4 output into PostgreSQL with the official OHDSI DDL.

The DDL in ``omop_ddl/postgresql`` is OHDSI's own (CommonDataModel, Apache 2.0,
pinned commit in ``omop_ddl/NOTICE.md``). The loader:

1. creates every CDM v5.4 table in one schema,
2. loads an OHDSI Athena vocabulary download (tab-separated files) if given,
3. loads the engine's CDM tables from ``omop/*.csv``,
4. adds a ``cdm_source`` row,
5. applies OHDSI's primary keys, indices and, with ``--fk``, all foreign keys,
6. runs concept conformance checks and writes ``omop/postgres_load_report.json``.

    python omop_postgres.py --dsn postgresql://postgres@localhost/omop \\
        --vocab /path/to/athena_download --fk
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

ROOT = Path(__file__).resolve().parent
DDL_DIR = ROOT / "omop_ddl" / "postgresql"
DDL_FILES = {
    "ddl": "OMOPCDM_postgresql_5.4_ddl.sql",
    "primary_keys": "OMOPCDM_postgresql_5.4_primary_keys.sql",
    "indices": "OMOPCDM_postgresql_5.4_indices.sql",
    "constraints": "OMOPCDM_postgresql_5.4_constraints.sql",
}

# Athena download file -> CDM table. Loaded when the file is present.
VOCAB_FILES = {
    "VOCABULARY.csv": "vocabulary",
    "DOMAIN.csv": "domain",
    "CONCEPT_CLASS.csv": "concept_class",
    "RELATIONSHIP.csv": "relationship",
    "CONCEPT.csv": "concept",
    "CONCEPT_RELATIONSHIP.csv": "concept_relationship",
    "CONCEPT_SYNONYM.csv": "concept_synonym",
    "CONCEPT_ANCESTOR.csv": "concept_ancestor",
    "DRUG_STRENGTH.csv": "drug_strength",
}

# Engine output, in load order (parents first).
CDM_TABLES = ["person", "observation_period", "visit_occurrence", "condition_occurrence", "measurement"]

# (table, column, expected domain). A non-zero concept id must exist, be
# valid, be standard and sit in this domain. Mirrors DQD's fkDomain and
# isStandardValidConcept checks.
CONCEPT_CHECKS = [
    ("person", "gender_concept_id", "Gender"),
    ("visit_occurrence", "visit_concept_id", "Visit"),
    ("visit_occurrence", "visit_type_concept_id", "Type Concept"),
    ("condition_occurrence", "condition_concept_id", "Condition"),
    ("condition_occurrence", "condition_type_concept_id", "Type Concept"),
    ("condition_occurrence", "condition_status_concept_id", "Condition Status"),
    ("visit_occurrence", "admitted_from_concept_id", "Visit"),
    ("visit_occurrence", "discharged_to_concept_id", "Visit"),
    ("measurement", "measurement_concept_id", "Measurement"),
    ("measurement", "measurement_type_concept_id", "Type Concept"),
    ("measurement", "unit_concept_id", "Unit"),
    ("observation_period", "period_type_concept_id", "Type Concept"),
]

# Source concept columns: a non-zero id must exist (any vocabulary, standard or not).
SOURCE_CHECKS = [
    ("condition_occurrence", "condition_source_concept_id"),
    ("measurement", "measurement_source_concept_id"),
    ("measurement", "unit_source_concept_id"),
]


def ddl_sql(kind: str, schema: str) -> str:
    text = (DDL_DIR / DDL_FILES[kind]).read_text(encoding="utf-8")
    return text.replace("@cdmDatabaseSchema", schema)


def _copy(cur: psycopg.Cursor[Any], table: str, path: Path, *, athena: bool) -> int:
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\r\n")
        sep = "\t" if athena else ","
        cols = ", ".join(c.strip().lower() for c in header.split(sep))
        if athena:
            # Athena files are tab-separated with no quoting; a backspace quote
            # character keeps quotes and backslashes in concept names literal.
            opts = "FORMAT csv, DELIMITER E'\\t', QUOTE E'\\b', NULL ''"
        else:
            opts = "FORMAT csv, NULL ''"
        with cur.copy(f"COPY {table} ({cols}) FROM STDIN WITH ({opts})") as copy:
            while chunk := fh.read(1 << 20):
                copy.write(chunk)
    return int(cur.rowcount)


def _load_cpt4(cur: psycopg.Cursor[Any], path: Path) -> int:
    """Athena ships CPT4 concepts without names (CPT4 is licensed through UMLS),
    in CONCEPT_CPT4.csv, while CONCEPT_RELATIONSHIP still points at them. Load
    them with a placeholder name ('CPT4 ' + code) so every OHDSI foreign key holds;
    Athena's cpt4 tool with a UMLS key fills the real names instead."""
    cur.execute("CREATE TEMP TABLE concept_cpt4 (LIKE concept)")
    cur.execute("ALTER TABLE concept_cpt4 ALTER COLUMN concept_name DROP NOT NULL")
    _copy(cur, "concept_cpt4", path, athena=True)
    cur.execute("""
        INSERT INTO concept
        SELECT c.concept_id, COALESCE(NULLIF(c.concept_name, ''), 'CPT4 ' || c.concept_code),
               c.domain_id, c.vocabulary_id, c.concept_class_id, c.standard_concept, c.concept_code,
               c.valid_start_date, c.valid_end_date, c.invalid_reason
        FROM concept_cpt4 c
        WHERE NOT EXISTS (SELECT 1 FROM concept x WHERE x.concept_id = c.concept_id)
    """)
    added = int(cur.rowcount)
    cur.execute("DROP TABLE concept_cpt4")
    return added


def _scalar(cur: psycopg.Cursor[Any], sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


# OHDSI condition era rule: occurrences of the same standard concept for one
# person merge when the gap between them is 30 days or less. An occurrence
# without an end date lasts one day.
CONDITION_ERA_SQL = """
WITH co AS (
  SELECT person_id, condition_concept_id,
         condition_start_date AS s,
         COALESCE(condition_end_date, condition_start_date + 1) AS e
  FROM condition_occurrence
  WHERE condition_concept_id <> 0
), ordered AS (
  SELECT *, MAX(e) OVER (PARTITION BY person_id, condition_concept_id ORDER BY s, e
                         ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_end
  FROM co
), grouped AS (
  SELECT *, SUM(CASE WHEN prev_end IS NULL OR s > prev_end + %(gap)s THEN 1 ELSE 0 END)
            OVER (PARTITION BY person_id, condition_concept_id ORDER BY s, e) AS grp
  FROM ordered
)
INSERT INTO condition_era (condition_era_id, person_id, condition_concept_id,
  condition_era_start_date, condition_era_end_date, condition_occurrence_count)
SELECT ROW_NUMBER() OVER (ORDER BY person_id, condition_concept_id, MIN(s)),
       person_id, condition_concept_id, MIN(s), MAX(e), COUNT(*)
FROM grouped
GROUP BY person_id, condition_concept_id, grp
"""
ERA_GAP_DAYS = 30


def conformance(cur: psycopg.Cursor[Any]) -> list[dict[str, Any]]:
    results = []
    for table, column, domain in CONCEPT_CHECKS:
        cur.execute(
            f"""
            SELECT
              count(*) FILTER (WHERE t.{column} <> 0) AS mapped,
              count(*) FILTER (WHERE t.{column} = 0) AS unmapped,
              count(*) FILTER (WHERE t.{column} <> 0 AND c.concept_id IS NULL) AS missing,
              count(*) FILTER (WHERE t.{column} <> 0 AND c.invalid_reason IS NOT NULL) AS invalid,
              count(*) FILTER (WHERE t.{column} <> 0
                               AND c.standard_concept IS DISTINCT FROM 'S') AS non_standard,
              count(*) FILTER (WHERE t.{column} <> 0 AND c.domain_id IS DISTINCT FROM %s) AS wrong_domain
            FROM {table} t LEFT JOIN concept c ON c.concept_id = t.{column}
            """,
            (domain,),
        )
        mapped, unmapped, missing, invalid, non_standard, wrong_domain = cur.fetchone() or (0,) * 6
        results.append({
            "table": table, "column": column, "domain": domain,
            "mapped": mapped, "unmapped": unmapped, "missing": missing, "invalid": invalid,
            "non_standard": non_standard, "wrong_domain": wrong_domain,
            "passed": missing == invalid == non_standard == wrong_domain == 0,
        })
    for table, column in SOURCE_CHECKS:
        missing = _scalar(
            cur,
            f"SELECT count(*) FROM {table} t LEFT JOIN concept c ON c.concept_id = t.{column} "
            f"WHERE t.{column} <> 0 AND c.concept_id IS NULL",
        )
        results.append({"table": table, "column": column, "missing": missing, "passed": missing == 0})
    return results


def load(
    dsn: str,
    *,
    schema: str = "cdm",
    vocab: Path | None = None,
    omop_dir: Path = ROOT / "omop",
    fk: bool = False,
    report_path: Path | None = None,
    source_name: str = "hl7-fhir-omop-engine synthetic feed",
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema": schema,
        "cdm_version": "5.4",
        "ddl": "OHDSI CommonDataModel (see omop_ddl/NOTICE.md)",
    }
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        cur.execute(f"CREATE SCHEMA {schema}")
        cur.execute(f"SET search_path TO {schema}")
        cur.execute(ddl_sql("ddl", schema))

        vocab_rows = {}
        if vocab:
            for fname, table in VOCAB_FILES.items():
                path = vocab / fname
                if path.exists():
                    vocab_rows[table] = _copy(cur, table, path, athena=True)
            cpt4 = vocab / "CONCEPT_CPT4.csv"
            if cpt4.exists():
                vocab_rows["concept_cpt4"] = _load_cpt4(cur, cpt4)
        report["vocabulary"] = {"folder": vocab.name if vocab else None, "rows": vocab_rows}
        report["vocabulary_version"] = (
            _scalar(cur, "SELECT vocabulary_version FROM vocabulary WHERE vocabulary_id = 'None'")
            if vocab else None
        )

        cdm_rows = {}
        for table in CDM_TABLES:
            path = omop_dir / f"{table}.csv"
            cdm_rows[table] = _copy(cur, table, path, athena=False) if path.exists() else 0
        cur.execute(CONDITION_ERA_SQL, {"gap": ERA_GAP_DAYS})
        cdm_rows["condition_era"] = int(cur.rowcount)
        report["cdm_rows"] = cdm_rows

        cdm_version_concept = _scalar(
            cur,
            "SELECT concept_id FROM concept WHERE vocabulary_id = 'CDM' AND concept_code = 'CDM v5.4'",
        ) or 0
        cur.execute(
            """
            INSERT INTO cdm_source (cdm_source_name, cdm_source_abbreviation, cdm_holder,
              source_description, source_release_date, cdm_release_date, cdm_version,
              cdm_version_concept_id, vocabulary_version)
            VALUES (%s, %s, %s, %s, %s, %s, '5.4', %s, %s)
            """,
            (source_name, "HL7ENGINE", "ECHOPI207",
             "Synthetic HL7 v2 feed through the FHIR R4 and OMOP pipeline",
             date.today(), date.today(), cdm_version_concept,
             report["vocabulary_version"] or "none"),
        )

        cur.execute(ddl_sql("primary_keys", schema))
        cur.execute(ddl_sql("indices", schema))
        report["primary_keys"] = True
        report["indices"] = True
        report["foreign_keys"] = False
        if fk:
            # The OHDSI v5.4 primary-key script has no key on VOCABULARY, but its
            # constraints script references vocabulary(vocabulary_id); PostgreSQL
            # refuses that foreign key without a unique key on the target.
            cur.execute("ALTER TABLE vocabulary ADD CONSTRAINT xpk_vocabulary PRIMARY KEY (vocabulary_id)")
            cur.execute(ddl_sql("constraints", schema))
            report["foreign_keys"] = True

        # Concept checks need a vocabulary; without one they would all fail.
        report["checks"] = conformance(cur) if vocab else []
        report["passed"] = all(c["passed"] for c in report["checks"])

    if report_path:
        report_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Load the OMOP CDM v5.4 output into PostgreSQL")
    ap.add_argument("--dsn", required=True, help="e.g. postgresql://postgres@localhost:5432/omop")
    ap.add_argument("--schema", default="cdm")
    ap.add_argument("--vocab", type=Path, help="folder with an OHDSI Athena download")
    ap.add_argument("--omop-dir", type=Path, default=ROOT / "omop")
    ap.add_argument("--fk", action="store_true", help="apply OHDSI foreign keys (needs a full vocabulary)")
    ap.add_argument("--report", type=Path, default=ROOT / "omop" / "postgres_load_report.json")
    args = ap.parse_args(argv)
    if args.fk and not args.vocab:
        ap.error("--fk needs --vocab: every concept id must exist in CONCEPT")
    report = load(args.dsn, schema=args.schema, vocab=args.vocab, omop_dir=args.omop_dir,
                  fk=args.fk, report_path=args.report)
    for c in report["checks"]:
        status = "PASS" if c["passed"] else "FAIL"
        print(f"{status}  {c['table']}.{c['column']}  " + json.dumps({k: v for k, v in c.items()
              if k not in {'table', 'column', 'passed'}}))
    print(f"rows: {report['cdm_rows']}  foreign keys: {report['foreign_keys']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
