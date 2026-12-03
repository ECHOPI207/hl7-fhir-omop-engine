"""Offline verification tests for the HL7 → FHIR → OMOP engine."""
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from hl7_parser import component, field, parse_message, parse_ts, split_feed
from to_fhir import build_canonical, to_fhir
from to_omop import build_omop, load_concept_map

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

# Converted to pytest: one test per original check() assertion.

def test_01_parser_reads_msh_9_message_type():
    seg = parse_message(A01)
    assert field(seg, "MSH", 9) == "ADT^A01", "parser reads MSH-9 message type"

def test_02_parser_reads_pid_3_mrn():
    seg = parse_message(A01)
    assert component(field(seg, "PID", 3), 0) == "MRN000001", "parser reads PID-3 MRN"

def test_03_parser_reads_pv1_19_visit_number():
    seg = parse_message(A01)
    assert field(seg, "PV1", 19) == "V000001", "parser reads PV1-19 visit number"

def test_04_hl7_timestamp_parsing():
    seg = parse_message(A01)
    assert parse_ts("20250101120000").year == 2025, "HL7 timestamp parsing"

def test_05_feed_splitting():
    seg = parse_message(A01)
    assert len(split_feed(A01 + "\r" + NO_PID)) == 2, "feed splitting"

def test_06_duplicate_control_id_skipped():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert stats["duplicates_skipped"] == 1, "duplicate control ID skipped"

def test_07_message_without_pid_rejected():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert stats["rejected"] == 1, "message without PID rejected"

def test_08_out_of_order_discharge_repaired():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert stats["repairs"] == 1, "out-of-order discharge repaired"

def test_09_unknown_lab_code_flagged():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert stats["unknown_lab_codes"] == 1, "unknown lab code flagged"

def test_10_unknown_lab_preserved():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert len(labs) == 1 and labs[0]["code"] == "XYZ-999", "unknown lab preserved"

def test_11_repaired_discharge_equals_admit():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert encounters["V000001"]["discharge"] == encounters["V000001"]["admit"], "repaired discharge equals admit"

def test_12_fhir_validation_clean_on_fixtures():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    assert problems == [], "FHIR validation clean on fixtures"

def test_13_unknown_code_uses_local_coding_system_in_fhir():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    assert obs["code"]["coding"][0]["system"].endswith("local-lab-codes"), "unknown code uses local coding system in FHIR"

def test_14_unknown_code_maps_to_concept_0_never_invented():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    assert tables["measurement"][0]["measurement_concept_id"] == 0, "unknown code maps to concept 0, never invented"

def test_15_source_code_preserved_in_omop():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    assert tables["measurement"][0]["measurement_source_value"] == "XYZ-999", "source code preserved in OMOP"

def test_16_e11_maps_to_verified_t2dm_concept():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    assert tables["condition_occurrence"][0]["condition_concept_id"] == 201826, "E11 maps to verified T2DM concept"

def test_17_male_gender_concept():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    assert tables["person"][0]["gender_concept_id"] == 8507, "male gender concept"

def test_18_round_trip_reconciliation_exact():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    s = json.loads((HERE / "summary.json").read_text())
    r = s["reconciliation"]
    assert r["fhir_equals_canonical"] and r["omop_equals_canonical"], "round-trip reconciliation exact"

def test_19_message_accounting_closes():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    s = json.loads((HERE / "summary.json").read_text())
    r = s["reconciliation"]
    assert r["hl7_messages_in_feed"] == r["processed"] + r["duplicates_skipped"] + r["rejected"], "message accounting closes"

def test_20_all_dq_checks_within_thresholds():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    s = json.loads((HERE / "summary.json").read_text())
    r = s["reconciliation"]
    assert all(c["passed"] for c in s["dq_checks"]), "all DQ checks within thresholds"

def test_21_sqlite_measurement_count_matches():
    seg = parse_message(A01)
    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
               if e["resource"]["resourceType"] == "Observation"][0]
    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    s = json.loads((HERE / "summary.json").read_text())
    r = s["reconciliation"]
    con = sqlite3.connect(HERE / "omop" / "omop.db")
    n = con.execute("SELECT COUNT(*) FROM measurement").fetchone()[0]
    assert n == r["omop_rows"]["measurement"], "SQLite measurement count matches"
