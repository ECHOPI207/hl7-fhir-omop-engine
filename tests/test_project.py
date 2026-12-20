"""Offline verification tests for the HL7 → FHIR → OMOP engine."""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from hl7_parser import component, field, parse_message, parse_ts, split_feed
from to_fhir import build_canonical, to_fhir
from to_omop import EHR_TYPE_CONCEPT_ID, build_omop, load_concept_map

sys.path.insert(0, str(HERE / "hl7_feed"))
from generate_feed import seg as build_seg

A01 = "\r".join([
    build_seg("MSH", {3: "EHR", 4: "HOSP", 5: "ENGINE", 6: "HOSP",
                      7: "20250101120000", 9: "ADT^A01", 10: "T001", 11: "P", 12: "2.5.1"}),
    build_seg("EVN", {1: "A01", 2: "20250101120000"}),
    build_seg("PID", {1: 1, 3: "MRN000001^^^HOSP^MR", 5: "DOE^JOHN", 7: "19800512", 8: "M"}),
    build_seg("PV1", {1: 1, 2: "I", 3: "CARD^101^1", 19: "V000001", 44: "20250101120000"}),
    build_seg("DG1", {1: 1, 3: "E11^Type 2 diabetes mellitus^I10", 6: "A"})])
ORU_UNKNOWN = ("MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|20250102100000||ORU^R01|T002|P|2.5.1\r"
               "PID|1||MRN000001^^^HOSP^MR||DOE^JOHN||19800512|M\r"
               "OBR|1||ORD1|LAB^Laboratory panel^L|||20250102100000\r"
               "OBX|1|NM|XYZ-999^Local assay X^LN||42||1-10|N|||F|||20250102100000")
A03_EARLY = "\r".join([
    build_seg("MSH", {3: "EHR", 4: "HOSP", 5: "ENGINE", 6: "HOSP",
                      7: "20241231120000", 9: "ADT^A03", 10: "T003", 11: "P", 12: "2.5.1"}),
    build_seg("EVN", {1: "A03", 2: "20241231120000"}),
    build_seg("PID", {1: 1, 3: "MRN000001^^^HOSP^MR", 5: "DOE^JOHN", 7: "19800512", 8: "M"}),
    build_seg("PV1", {1: 1, 2: "I", 19: "V000001", 44: "20250101120000", 45: "20241231120000"})])
NO_PID = ("MSH|^~\\&|EHR|HOSP|ENGINE|HOSP|20250101120000||ADT^A01|T004|P|2.5.1\r"
          "EVN|A01|20250101120000")

FEED = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])


@pytest.fixture(scope="module")
def canonical():
    return build_canonical(FEED)


@pytest.fixture(scope="module")
def fhir(canonical):
    patients, encounters, labs, conditions, log, stats = canonical
    return to_fhir(patients, encounters, labs, conditions)


@pytest.fixture(scope="module")
def omop(canonical):
    patients, encounters, labs, conditions, log, stats = canonical
    return build_omop(patients, encounters, labs, conditions, load_concept_map())


@pytest.fixture(scope="module")
def summary():
    return json.loads((HERE / "summary.json").read_text())


def first_observation(bundles):
    return [e["resource"] for e in bundles["MRN000001"]["entry"]
            if e["resource"]["resourceType"] == "Observation"][0]


def test_01_parser_reads_msh_9_message_type():
    assert field(parse_message(A01), "MSH", 9) == "ADT^A01"


def test_02_parser_reads_pid_3_mrn():
    assert component(field(parse_message(A01), "PID", 3), 0) == "MRN000001"


def test_03_parser_reads_pv1_19_visit_number():
    assert field(parse_message(A01), "PV1", 19) == "V000001"


def test_04_hl7_timestamp_parsing():
    assert parse_ts("20250101120000") == datetime(2025, 1, 1, 12, 0, 0)


def test_05_feed_splitting():
    assert len(split_feed(A01 + "\r" + NO_PID)) == 2


def test_06_duplicate_control_id_skipped(canonical):
    assert canonical[5]["duplicates_skipped"] == 1


def test_07_message_without_pid_rejected(canonical):
    assert canonical[5]["rejected"] == 1


def test_08_out_of_order_discharge_repaired(canonical):
    assert canonical[5]["repairs"] == 1


def test_09_unknown_lab_code_flagged(canonical):
    assert canonical[5]["unknown_lab_codes"] == 1


def test_10_unknown_lab_preserved(canonical):
    labs = canonical[2]
    assert len(labs) == 1 and labs[0]["code"] == "XYZ-999"


def test_11_repaired_discharge_equals_admit(canonical):
    encounters = canonical[1]
    assert encounters["V000001"]["discharge"] == encounters["V000001"]["admit"]


def test_12_fhir_validation_clean_on_fixtures(fhir):
    assert fhir[2] == []


def test_13_unknown_code_uses_local_coding_system_in_fhir(fhir):
    obs = first_observation(fhir[0])
    assert obs["code"]["coding"][0]["system"].endswith("local-lab-codes")


def test_14_unknown_code_maps_to_concept_0_never_invented(omop):
    assert omop["measurement"][0]["measurement_concept_id"] == 0


def test_15_source_code_preserved_in_omop(omop):
    assert omop["measurement"][0]["measurement_source_value"] == "XYZ-999"


def test_16_e11_maps_to_verified_t2dm_concept(omop):
    assert omop["condition_occurrence"][0]["condition_concept_id"] == 201826


def test_17_male_gender_concept(omop):
    assert omop["person"][0]["gender_concept_id"] == 8507


def test_18_round_trip_reconciliation_exact(summary):
    r = summary["reconciliation"]
    assert r["fhir_equals_canonical"] and r["omop_equals_canonical"]


def test_19_message_accounting_closes(summary):
    r = summary["reconciliation"]
    assert r["hl7_messages_in_feed"] == r["processed"] + r["duplicates_skipped"] + r["rejected"]


def test_20_all_dq_checks_within_thresholds(summary):
    assert all(c["passed"] for c in summary["dq_checks"])


def test_21_sqlite_measurement_count_matches(summary):
    con = sqlite3.connect(HERE / "omop" / "omop.db")
    n = con.execute("SELECT COUNT(*) FROM measurement").fetchone()[0]
    assert n == summary["reconciliation"]["omop_rows"]["measurement"]


# --- Regression tests for fixes made on 2026-12-20 ---------------------------

@pytest.mark.parametrize("raw, expected", [
    ("19471108", datetime(1947, 11, 8)),   # was parsed as 1947-01-01
    ("20010715", datetime(2001, 7, 15)),
    ("19800512", datetime(1980, 5, 12)),
])
def test_22_date_only_values_parse_to_the_same_calendar_date(raw, expected):
    assert parse_ts(raw) == expected


def test_23_explicit_utc_offset_is_honoured():
    assert parse_ts("20250318170000+0200") == datetime(2025, 3, 18, 15, 0, 0)


def test_24_feed_birth_dates_match_pid_7():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    patients = build_canonical(feed)[0]
    for text in split_feed(feed):
        seg = parse_message(text)
        mrn = component(field(seg, "PID", 3), 0)
        raw = field(seg, "PID", 7)
        if mrn in patients and len(raw) == 8 and patients[mrn]["birth_date"]:
            assert patients[mrn]["birth_date"] == f"{raw[:4]}-{raw[4:6]}-{raw[6:]}", mrn


def test_25_msh_inside_a_field_does_not_split_a_message():
    note = ORU_UNKNOWN + "\rNTE|1||Sample relabelled per MSH protocol"
    assert len(split_feed(note)) == 1


def test_26_no_null_values_in_fhir_json():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    bundles = to_fhir(*build_canonical(feed)[:4])[0]

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                assert v is not None, "FHIR JSON must not contain null"
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for b in bundles.values():
        walk(b)


def test_27_open_encounter_has_no_period_end(fhir):
    for b in fhir[0].values():
        for e in b["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Encounter" and r["status"] == "in-progress":
                assert "end" not in r["period"]


def test_28_omop_v54_type_concepts(omop):
    assert {r["visit_type_concept_id"] for r in omop["visit_occurrence"]} == {EHR_TYPE_CONCEPT_ID}
    assert {r["measurement_type_concept_id"] for r in omop["measurement"]} == {EHR_TYPE_CONCEPT_ID}
    assert {r["condition_type_concept_id"] for r in omop["condition_occurrence"]} == {EHR_TYPE_CONCEPT_ID}


def test_29_every_bundle_entry_has_a_full_url(fhir):
    for b in fhir[0].values():
        for e in b["entry"]:
            r = e["resource"]
            assert e["fullUrl"].endswith(f"/{r['resourceType']}/{r['id']}")


def test_30_loinc_display_is_the_official_name():
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    bundles = to_fhir(*build_canonical(feed)[:4])[0]
    names = {k: v["source_name"] for (voc, k), v in load_concept_map().items() if voc == "LOINC"}
    for b in bundles.values():
        for e in b["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Observation":
                c = r["code"]["coding"][0]
                if c["system"] == "http://loinc.org":
                    assert c["display"] == names[c["code"]]
