"""Offline verification tests for the HL7 → FHIR → OMOP engine."""
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).parent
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


def check(cond, msg):
    print(("PASS" if cond else "FAIL"), "-", msg)
    if not cond:
        raise AssertionError(msg)


def main():
    seg = parse_message(A01)
    check(field(seg, "MSH", 9) == "ADT^A01", "parser reads MSH-9 message type")
    check(component(field(seg, "PID", 3), 0) == "MRN000001", "parser reads PID-3 MRN")
    check(field(seg, "PV1", 19) == "V000001", "parser reads PV1-19 visit number")
    check(parse_ts("20250101120000").year == 2025, "HL7 timestamp parsing")
    check(len(split_feed(A01 + "\r" + NO_PID)) == 2, "feed splitting")

    feed = "\r".join([A01, ORU_UNKNOWN, A03_EARLY, NO_PID, A01])  # last A01 = duplicate
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    check(stats["duplicates_skipped"] == 1, "duplicate control ID skipped")
    check(stats["rejected"] == 1, "message without PID rejected")
    check(stats["repairs"] == 1, "out-of-order discharge repaired")
    check(stats["unknown_lab_codes"] == 1, "unknown lab code flagged")
    check(len(labs) == 1 and labs[0]["code"] == "XYZ-999", "unknown lab preserved")
    check(encounters["V000001"]["discharge"] == encounters["V000001"]["admit"],
          "repaired discharge equals admit")

    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    check(problems == [], "FHIR validation clean on fixtures")
    obs = [e["resource"] for e in bundles["MRN000001"]["entry"]
           if e["resource"]["resourceType"] == "Observation"][0]
    check(obs["code"]["coding"][0]["system"].endswith("local-lab-codes"),
          "unknown code uses local coding system in FHIR")

    cmap = load_concept_map()
    tables = build_omop(patients, encounters, labs, conditions, cmap)
    check(tables["measurement"][0]["measurement_concept_id"] == 0,
          "unknown code maps to concept 0, never invented")
    check(tables["measurement"][0]["measurement_source_value"] == "XYZ-999",
          "source code preserved in OMOP")
    check(tables["condition_occurrence"][0]["condition_concept_id"] == 201826,
          "E11 maps to verified T2DM concept")
    check(tables["person"][0]["gender_concept_id"] == 8507, "male gender concept")

    s = json.loads((HERE / "summary.json").read_text())
    r = s["reconciliation"]
    check(r["fhir_equals_canonical"] and r["omop_equals_canonical"],
          "round-trip reconciliation exact")
    check(r["hl7_messages_in_feed"] == r["processed"] + r["duplicates_skipped"] + r["rejected"],
          "message accounting closes")
    check(all(c["passed"] for c in s["dq_checks"]), "all DQ checks within thresholds")
    con = sqlite3.connect(HERE / "omop" / "omop.db")
    n = con.execute("SELECT COUNT(*) FROM measurement").fetchone()[0]
    check(n == r["omop_rows"]["measurement"], "SQLite measurement count matches")
    con.close()
    for f in ["CASE_STUDY.pdf", "REPORT.md", "DATA_DICTIONARY.md", "error_log.csv",
              "figures/flow_diagram.png", "figures/dq_checks.png",
              "fhir_bundles/bundle_MRN000001.json", "omop/person.csv",
              "mapping/concept_map.csv", "hl7_feed/feed.hl7"]:
        check((HERE / f).exists(), f"deliverable {f} exists")
    print("\nAll P3 tests passed.")


if __name__ == "__main__":
    main()
