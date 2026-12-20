"""OMOP CDM v5.4 on PostgreSQL with the official OHDSI DDL.

Runs when POSTGRES_DSN points at a database the tests may write to (CI sets it);
skipped otherwise.
"""
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "mini_athena"
DSN = os.environ.get("POSTGRES_DSN")

pytestmark = pytest.mark.skipif(not DSN, reason="POSTGRES_DSN not set")


@pytest.fixture(scope="module")
def cdm_dir(tmp_path_factory):
    from to_fhir import build_canonical
    from to_omop import build_omop, write_omop
    from vocab import AthenaVocabulary

    feed = (ROOT / "hl7_feed" / "feed.hl7").read_text()
    patients, encounters, labs, conditions, _log, _stats = build_canonical(feed)
    tables = build_omop(patients, encounters, labs, conditions, AthenaVocabulary(FIXTURE))
    out = tmp_path_factory.mktemp("cdm")
    write_omop(tables, out_dir=out)
    return out, {k: len(v) for k, v in tables.items()}


def test_load_with_all_ohdsi_foreign_keys(cdm_dir, tmp_path):
    import omop_postgres

    out, counts = cdm_dir
    report = omop_postgres.load(DSN, schema="cdm_test", vocab=FIXTURE, omop_dir=out, fk=True,
                                report_path=tmp_path / "report.json")
    assert report["foreign_keys"] and report["primary_keys"]
    assert report["cdm_rows"]["condition_era"] > 0
    for table in omop_postgres.CDM_TABLES:
        assert report["cdm_rows"][table] == counts[table]
    assert report["passed"], [c for c in report["checks"] if not c["passed"]]
    assert json.loads((tmp_path / "report.json").read_text())["passed"]


def test_conformance_catches_concepts_missing_from_the_vocabulary(tmp_path):
    """The committed output uses the curated map's real Athena ids; the fixture
    vocabulary does not hold them, so the checks must report them as missing."""
    import omop_postgres

    report = omop_postgres.load(DSN, schema="cdm_neg", vocab=FIXTURE, omop_dir=ROOT / "omop")
    assert not report["passed"]
    meas = next(c for c in report["checks"] if c["column"] == "measurement_concept_id")
    assert meas["missing"] > 0


def test_cdm_source_row(cdm_dir):
    import psycopg

    import omop_postgres

    out, _ = cdm_dir
    omop_postgres.load(DSN, schema="cdm_src", vocab=FIXTURE, omop_dir=out)
    with psycopg.connect(DSN) as conn:
        row = conn.execute("SELECT cdm_version, vocabulary_version FROM cdm_src.cdm_source").fetchone()
    assert row == ("5.4", "FIXTURE")


def test_fk_requires_vocab():
    import omop_postgres

    with pytest.raises(SystemExit):
        omop_postgres.main(["--dsn", DSN, "--fk"])


def test_condition_era_covers_every_mapped_occurrence(cdm_dir):
    import psycopg

    import omop_postgres

    out, _ = cdm_dir
    omop_postgres.load(DSN, schema="cdm_era", vocab=FIXTURE, omop_dir=out)
    with psycopg.connect(DSN) as conn:
        uncovered = conn.execute("""
            SELECT count(*) FROM cdm_era.condition_occurrence co
            WHERE co.condition_concept_id <> 0 AND NOT EXISTS (
              SELECT 1 FROM cdm_era.condition_era ce
              WHERE ce.person_id = co.person_id
                AND ce.condition_concept_id = co.condition_concept_id
                AND co.condition_start_date BETWEEN ce.condition_era_start_date
                                                AND ce.condition_era_end_date)""").fetchone()[0]
        counted, mapped = conn.execute("""
            SELECT (SELECT sum(condition_occurrence_count) FROM cdm_era.condition_era),
                   (SELECT count(*) FROM cdm_era.condition_occurrence
                    WHERE condition_concept_id <> 0)""").fetchone()
    assert uncovered == 0
    assert counted == mapped


def test_condition_era_merges_within_30_days(tmp_path):
    """Two occurrences 20 days apart form one era; a third 60 days later starts another."""
    import csv

    import psycopg

    import omop_postgres

    out = tmp_path / "cdm"
    out.mkdir()
    rows = {
        "person": [{"person_id": 1, "gender_concept_id": 8507, "year_of_birth": 1970,
                    "race_concept_id": 0, "ethnicity_concept_id": 0}],
        "condition_occurrence": [
            {"condition_occurrence_id": i, "person_id": 1, "condition_concept_id": 201826,
             "condition_start_date": d, "condition_type_concept_id": 32817}
            for i, d in enumerate(["2025-01-01", "2025-01-21", "2025-03-22"], start=1)
        ],
    }
    for table, data in rows.items():
        with open(out / f"{table}.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    omop_postgres.load(DSN, schema="cdm_era2", vocab=FIXTURE, omop_dir=out)
    with psycopg.connect(DSN) as conn:
        eras = conn.execute("""SELECT condition_era_start_date::text, condition_era_end_date::text,
                                      condition_occurrence_count
                               FROM cdm_era2.condition_era ORDER BY 1""").fetchall()
    assert eras == [("2025-01-01", "2025-01-22", 2), ("2025-03-22", "2025-03-23", 1)]


def test_cpt4_concepts_without_names_get_a_placeholder(cdm_dir, tmp_path):
    import shutil

    import psycopg

    import omop_postgres

    vocab = tmp_path / "vocab"
    shutil.copytree(FIXTURE, vocab)
    header = (FIXTURE / "CONCEPT.csv").read_text().splitlines()[0]
    (vocab / "CONCEPT_CPT4.csv").write_text(
        header + "\n2000000099\t\tProcedure\tCPT4\tCPT4\tS\t99999\t19700101\t20991231\t\n")
    with open(vocab / "VOCABULARY.csv", "a") as fh:
        fh.write("CPT4\tCPT4 (FIXTURE)\tfixture\t\t0\n")
    with open(vocab / "DOMAIN.csv", "a") as fh:
        fh.write("Procedure\tProcedure (FIXTURE)\t0\n")
    with open(vocab / "CONCEPT_CLASS.csv", "a") as fh:
        fh.write("CPT4\tCPT4 (FIXTURE)\t0\n")
    out, _ = cdm_dir
    report = omop_postgres.load(DSN, schema="cdm_cpt4", vocab=vocab, omop_dir=out, fk=True)
    assert report["vocabulary"]["rows"]["concept_cpt4"] == 1
    with psycopg.connect(DSN) as conn:
        name = conn.execute("SELECT concept_name FROM cdm_cpt4.concept WHERE concept_id = 2000000099").fetchone()
    assert name == ("CPT4 99999",)


def test_hl7_unit_is_looked_up_as_ucum():
    from to_omop import _ucum
    assert _ucum("10^9/L") == "10*9/L"
    assert _ucum("mg/dL") == "mg/dL"
