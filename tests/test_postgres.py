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
