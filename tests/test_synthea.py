import json
from pathlib import Path

from to_fhir import build_canonical, to_fhir
from to_omop import build_omop, load_concept_map
from vocab import AthenaVocabulary

HERE = Path(__file__).resolve().parents[1]
MINI = HERE / "tests" / "fixtures" / "synthea_mini"


def _convert():
    import sys
    sys.path.insert(0, str(HERE / "hl7_feed"))
    import synthea_to_hl7
    return synthea_to_hl7.convert(MINI)


def test_converter_keeps_inpatient_and_emergency_lab_results_only():
    feed, counts = _convert()
    assert counts == {"patients": 2, "encounters": 2, "results": 3, "diagnoses": 2, "messages": 6}
    assert "8867-4" not in feed          # vital sign left out
    assert "5778-6" not in feed          # text result left out
    assert "|E|" in feed and "^SCT|" in feed


def test_engine_reads_the_converted_feed_end_to_end():
    feed, _ = _convert()
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    assert (len(patients), len(encounters), len(labs), len(conditions)) == (2, 2, 3, 2)
    assert stats["rejected"] == 0 and stats["unknown_lab_codes"] == 0
    assert {c["vocabulary"] for c in conditions} == {"SNOMED"}
    bundles, counts, problems = to_fhir(patients, encounters, labs, conditions)
    assert problems == []
    resources = [e["resource"] for b in bundles.values() for e in b["entry"]]
    classes = {r["class"]["code"] for r in resources if r["resourceType"] == "Encounter"}
    assert classes == {"IMP", "EMER"}
    cond_systems = {r["code"]["coding"][0]["system"] for r in resources if r["resourceType"] == "Condition"}
    assert cond_systems == {"http://snomed.info/sct"}
    loinc = {r["code"]["coding"][0]["system"] for r in resources if r["resourceType"] == "Observation"}
    assert loinc == {"http://loinc.org"}   # 33914-3 is not in the curated list, still LOINC


def test_omop_visit_concepts_and_snomed_conditions():
    feed, _ = _convert()
    p, e, l, c, _log, _stats = build_canonical(feed)
    tables = build_omop(p, e, l, c, load_concept_map())
    assert sorted(v["visit_concept_id"] for v in tables["visit_occurrence"]) == [9201, 9203]
    fixture = AthenaVocabulary(HERE / "tests" / "fixtures" / "mini_athena")
    assert fixture.standard("SNOMED", "44054006") == [201826]


def test_committed_synthea_summary_reconciles():
    s = json.loads((HERE / "results" / "synthea" / "summary.json").read_text())
    r = s["reconciliation"]
    assert r["rejected"] == 0 and r["duplicates_skipped"] == 0
    assert r["fhir_equals_canonical"] and r["omop_equals_canonical"]
    assert r["canonical_encounters"] == s["feed_manifest"]["encounters"]
    assert r["canonical_labs"] == s["feed_manifest"]["results"]
