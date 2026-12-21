"""Run the full HL7 → FHIR → OMOP pipeline and write summary + logs."""
import argparse
import csv
import json
from pathlib import Path

from dq_checks import run_checks
from to_fhir import build_canonical, to_fhir, write_samples
from to_omop import build_omop, load_concept_map, write_omop

HERE = Path(__file__).parent


def main(argv=None):
    ap = argparse.ArgumentParser(description="HL7 v2 -> FHIR R4 -> OMOP CDM v5.4")
    ap.add_argument("--vocab", help="folder with Athena CONCEPT.csv and CONCEPT_RELATIONSHIP.csv")
    ap.add_argument("--all-bundles", metavar="DIR",
                    help="also write every patient's FHIR bundle to DIR (for the official validator)")
    ap.add_argument("--deidentify", action="store_true",
                    help="pseudonymise ids, shift dates per person, cap ages; key in OMOP_DEID_KEY")
    args = ap.parse_args(argv)
    feed = (HERE / "hl7_feed" / "feed.hl7").read_text()
    manifest = json.loads((HERE / "hl7_feed" / "feed_manifest.json").read_text())
    patients, encounters, labs, conditions, log, stats = build_canonical(feed)
    bundles, fhir_counts, problems = to_fhir(patients, encounters, labs, conditions)
    write_samples(bundles, HERE / "fhir_bundles", n=5)
    if args.all_bundles:
        write_samples(bundles, args.all_bundles, n=None)
    concept_map = load_concept_map()
    if args.vocab:
        from vocab import AthenaVocabulary
        tables = build_omop(patients, encounters, labs, conditions, AthenaVocabulary(args.vocab))
    else:
        tables = build_omop(patients, encounters, labs, conditions, concept_map)
    deid_summary = None
    if args.deidentify:
        from deid import deidentify, key_from_env
        deid_summary = deidentify(tables, key_from_env(), tables.excluded["extraction_date"],
                                  tables.excluded)
    write_omop(tables)
    checks, coverage, cohorts = run_checks()

    with open(HERE / "error_log.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["level", "control_id", "issue"])
        w.writeheader()
        w.writerows(log)

    omop_counts = {k: len(v) for k, v in tables.items()}
    reconciliation = {
        "hl7_messages_in_feed": stats["messages_total"],
        "duplicates_skipped": stats["duplicates_skipped"],
        "rejected": stats["rejected"],
        "processed": stats["messages_total"] - stats["duplicates_skipped"] - stats["rejected"],
        "canonical_patients": len(patients),
        "canonical_encounters": len(encounters),
        "canonical_labs": len(labs),
        "canonical_conditions": len(conditions),
        "fhir_resources": fhir_counts,
        "omop_rows": omop_counts,
        "fhir_equals_canonical": (
            fhir_counts["Patient"] == len(patients)
            and fhir_counts["Encounter"] == len(encounters)
            and fhir_counts["Observation"] == len(labs)
            and fhir_counts["Condition"] == len(conditions)),
        "omop_excluded": tables.excluded,
        "omop_equals_canonical": (
            omop_counts["person"] + len(tables.excluded["persons"]) == len(patients)
            and omop_counts["visit_occurrence"] + tables.excluded["visits"] == len(encounters)
            and omop_counts["measurement"] + tables.excluded["measurements"] == len(labs)
            and tables.excluded["condition_sources_loaded"] + tables.excluded["conditions"]
            == len(conditions)),
    }
    summary = {
        "feed_manifest": manifest,
        "engine_stats": stats,
        "reconciliation": reconciliation,
        "fhir_validation_problems": problems,
        "dq_checks": checks,
        "concept_coverage": coverage,
        "cohorts": cohorts,
        "error_log_entries": len(log),
        "deidentification": deid_summary,
        "unmapped_codes": sorted({l["code"] for l in labs
                                  if (("LOINC", l["code"]) not in concept_map
                                      or concept_map[("LOINC", l["code"])]["omop_concept_id"] == "0")}),
    }
    (HERE / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: summary[k] for k in
                      ("engine_stats", "reconciliation", "concept_coverage", "cohorts")},
                     indent=1))
    print("DQ:", [(c["check"], c["failures"], c["passed"]) for c in checks])
    print("FHIR problems:", problems)


if __name__ == "__main__":
    main()
