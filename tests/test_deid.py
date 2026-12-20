import csv
from datetime import date

import pytest

import deid
from to_fhir import build_canonical
from to_omop import build_omop, load_concept_map, write_omop

KEY = b"k" * 40


@pytest.fixture(scope="module")
def raw():
    from pathlib import Path
    feed = (Path(__file__).resolve().parents[1] / "hl7_feed" / "feed.hl7").read_text()
    patients, encounters, labs, conditions, _log, _stats = build_canonical(feed)
    return patients, encounters, labs, conditions


def _tables(raw):
    return build_omop(*raw, load_concept_map())


def test_no_mrn_or_visit_number_left_in_any_table(raw, tmp_path):
    tables = _tables(raw)
    mrns = {p["person_source_value"] for p in tables["person"]}
    visits = {v["visit_source_value"] for v in tables["visit_occurrence"]}
    deid.deidentify(tables, KEY, tables.excluded["extraction_date"], tables.excluded)
    write_omop(tables, out_dir=tmp_path)
    text = "".join(p.read_text() for p in tmp_path.glob("*.csv"))
    assert not any(m in text for m in mrns)
    assert not any(v in text for v in visits)
    assert not any(m in str(tables.excluded) for m in mrns)


def test_birth_keeps_year_only(raw):
    tables = _tables(raw)
    deid.deidentify(tables, KEY, tables.excluded["extraction_date"])
    for p in tables["person"]:
        assert p["month_of_birth"] is None and p["day_of_birth"] is None and p["birth_datetime"] is None
        assert isinstance(p["year_of_birth"], int)


def test_intervals_inside_a_record_are_kept(raw):
    before = _tables(raw)
    after = _tables(raw)
    deid.deidentify(after, KEY, after.excluded["extraction_date"])
    for b, a in zip(before["visit_occurrence"], after["visit_occurrence"], strict=True):
        los_b = date.fromisoformat(b["visit_end_date"]) - date.fromisoformat(b["visit_start_date"])
        los_a = date.fromisoformat(a["visit_end_date"]) - date.fromisoformat(a["visit_start_date"])
        assert los_a == los_b
        shift = (date.fromisoformat(a["visit_start_date"]) - date.fromisoformat(b["visit_start_date"])).days
        assert -365 <= shift <= -1


def test_one_shift_per_person_across_tables(raw):
    before = _tables(raw)
    after = _tables(raw)
    deid.deidentify(after, KEY, after.excluded["extraction_date"])
    shifts = {}
    for table, col in (("visit_occurrence", "visit_start_date"), ("measurement", "measurement_date"),
                       ("condition_occurrence", "condition_start_date")):
        for b, a in zip(before[table], after[table], strict=True):
            if b[col]:
                d = (date.fromisoformat(a[col]) - date.fromisoformat(b[col])).days
                assert shifts.setdefault(a["person_id"], d) == d


def test_pseudonyms_are_stable_and_key_dependent():
    assert deid.pseudonym(KEY, "MRN000001") == deid.pseudonym(KEY, "MRN000001")
    assert deid.pseudonym(KEY, "MRN000001") != deid.pseudonym(b"x" * 40, "MRN000001")
    assert len(deid.pseudonym(KEY, "MRN000001")) == 32


def test_ages_above_89_are_grouped_at_90():
    tables = {"person": [
        {"person_id": 1, "person_source_value": "A", "year_of_birth": 1930, "month_of_birth": 3,
         "day_of_birth": 1, "birth_datetime": "1930-03-01T00:00:00"},
        {"person_id": 2, "person_source_value": "B", "year_of_birth": 1980, "month_of_birth": 6,
         "day_of_birth": 15, "birth_datetime": "1980-06-15T00:00:00"},
    ]}
    summary = deid.deidentify(tables, KEY, "2025-07-12")
    assert tables["person"][0]["year_of_birth"] == 2025 - 90
    assert tables["person"][1]["year_of_birth"] in (1979, 1980)
    assert summary["ages_capped_at_90"] == 1


def test_key_is_required(monkeypatch):
    monkeypatch.delenv("OMOP_DEID_KEY", raising=False)
    with pytest.raises(SystemExit):
        deid.key_from_env()
    monkeypatch.setenv("OMOP_DEID_KEY", "short")
    with pytest.raises(SystemExit):
        deid.key_from_env()
    monkeypatch.setenv("OMOP_DEID_KEY", "z" * 32)
    assert deid.key_from_env() == b"z" * 32


def test_deidentified_output_loads_into_the_typed_tables(raw, tmp_path):
    import sqlite3
    tables = _tables(raw)
    deid.deidentify(tables, KEY, tables.excluded["extraction_date"], tables.excluded)
    write_omop(tables, out_dir=tmp_path)
    con = sqlite3.connect(tmp_path / "omop.db")
    try:
        assert con.execute("SELECT count(*) FROM person").fetchone()[0] == len(tables["person"])
    finally:
        con.close()
    with open(tmp_path / "person.csv") as fh:
        assert all(len(r["person_source_value"]) == 32 for r in csv.DictReader(fh))
