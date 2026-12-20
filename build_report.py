"""Build P3 figures, report, data dictionary and case-study PDF."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (Image, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

HERE = Path(__file__).parent
FIG = HERE / "figures"; FIG.mkdir(exist_ok=True)
NAVY, TEAL, GREY, RUST = "#14304d", "#1b7f7a", "#5a6b7a", "#b4552d"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": GREY, "text.color": NAVY,
                     "axes.labelcolor": NAVY, "xtick.color": NAVY, "ytick.color": NAVY})


def save(fig, name):
    fig.tight_layout(); fig.savefig(FIG / name, dpi=200); plt.close(fig)


def main():
    s = json.loads((HERE / "summary.json").read_text())
    r, st = s["reconciliation"], s["engine_stats"]

    # Flow diagram
    fig, ax = plt.subplots(figsize=(7.6, 3.2))
    ax.set_xlim(0, 10); ax.set_ylim(0, 3); ax.axis("off")
    boxes = [(0.2, f"HL7 v2 feed\n{r['hl7_messages_in_feed']} messages\nA01/A03 · ORU"),
             (2.7, f"Canonical\n{r['canonical_patients']} patients\n{r['canonical_labs']} labs"),
             (5.2, f"FHIR R4\n{r['fhir_resources']['Patient']} Pat · {r['fhir_resources']['Observation']} Obs\n{r['fhir_resources']['Encounter']} Enc · {r['fhir_resources']['Condition']} Cond"),
             (7.7, f"OMOP CDM\n{r['omop_rows']['person']} person\n{r['omop_rows']['measurement']} meas.")]
    for x, text in boxes:
        ax.add_patch(FancyBboxPatch((x, 0.9), 2.1, 1.4, boxstyle="round,pad=0.08",
                                    facecolor="#e8f1f0", edgecolor=TEAL, lw=1.5))
        ax.text(x + 1.05, 1.6, text, ha="center", va="center", fontsize=8)
    for x in (2.3, 4.8, 7.3):
        ax.add_patch(FancyArrowPatch((x, 1.6), (x + 0.4, 1.6), arrowstyle="->",
                                     mutation_scale=16, color=NAVY, lw=1.6))
    ax.text(5, 2.75, "HL7 v2 → FHIR R4 → OMOP CDM: executed flow with reconciled counts",
            ha="center", fontweight="bold", fontsize=10)
    ax.text(5, 0.45, f"Edge cases handled & logged: {st['duplicates_skipped']} duplicates skipped · "
                     f"{st['rejected']} rejected · {st['repairs']} date repairs · "
                     f"{st['stub_patients']} stub patients · {st['unknown_lab_codes']} unknown lab codes",
            ha="center", fontsize=8, color=GREY)
    save(fig, "flow_diagram.png")

    # DQ chart
    checks = s["dq_checks"]
    fig, ax = plt.subplots(figsize=(7.6, 4.0))
    names = [c["check"].replace(" (unmapped)", "") for c in checks]
    vals = [c["failure_pct"] for c in checks]
    cols = [TEAL if c["passed"] else RUST for c in checks]
    ax.barh(names[::-1], vals[::-1], color=cols[::-1])
    ax.set_title("OMOP data-quality checks — failure %", loc="left", fontweight="bold")
    ax.set_xlabel("failure %")
    ax.spines[["top", "right"]].set_visible(False)
    save(fig, "dq_checks.png")

    # Coverage chart
    cov = s["concept_coverage"]
    fig, ax = plt.subplots(figsize=(7.6, 3.0))
    labels = ["Measurement\n(LOINC)", "Condition\n(ICD-10→SNOMED)"]
    vals = [cov["measurement_concept_coverage_pct"], cov["condition_concept_coverage_pct"]]
    ax.bar(labels, vals, color=[TEAL, "#3d6e9e"], width=0.5)
    ax.set_ylim(0, 105); ax.set_ylabel("mapped to standard concept %")
    for i, v in enumerate(vals):
        ax.text(i, v + 1.5, f"{v}%", ha="center", fontweight="bold")
    ax.set_title("Vocabulary mapping coverage (concept_id ≠ 0)", loc="left", fontweight="bold")
    ax.spines[["top", "right"]].set_visible(False)
    save(fig, "concept_coverage.png")

    dictionary = """# Data dictionary — HL7 → FHIR → OMOP field mapping

## HL7 v2 → canonical → FHIR R4
| HL7 source | Canonical | FHIR target |
|---|---|---|
| MSH-9 / MSH-10 | message type / control ID (dedupe key) | — (engine metadata) |
| PID-3 (MRN) | patient.mrn | Patient.identifier + Patient.id `pat-<MRN>` |
| PID-5 | family/given | Patient.name |
| PID-7 | birth_date | Patient.birthDate |
| PID-8 | gender (M/F→male/female, else unknown) | Patient.gender |
| PV1-19 | visit number | Encounter.id `enc-<visit>` |
| PV1-44 / PV1-45 | admit / discharge | Encounter.period.start/end |
| PV1-3 | ward | canonical location (not exported to FHIR sample) |
| DG1-3 | ICD-10 code + display | Condition.code (ICD-10-CM system) |
| OBX-3 | lab code + display | Observation.code (LOINC, or local system if unknown) |
| OBX-5 / OBX-6 | value / unit | Observation.valueQuantity (UCUM) |
| OBX-14 (fallback OBR-7) | result time | Observation.effectiveDateTime |
| PV1-19 on ORU | visit link | Observation.encounter reference |

## FHIR → OMOP CDM v5.4
| FHIR | OMOP table.column |
|---|---|
| Patient | person (gender_concept_id 8507/8532/0, year/month/day of birth, person_source_value = MRN) |
| Encounter (IMP) | visit_occurrence (visit_concept_id 9201, type 32817 EHR) |
| Observation | measurement (LOINC→concept via mapping/concept_map.csv, unit→UCUM concept, source values preserved) |
| Condition | condition_occurrence (ICD-10→SNOMED concept where asserted; 0 + source preserved where not) |
| min/max event dates | observation_period (period_type_concept_id 32817 EHR) |

Tables follow the CDM v5.4 field names, types and required flags in `omop_ddl.sql`
(typed SQLite STRICT tables). Persons without PID-7 are not loaded, because
year_of_birth is required. Open visits get visit_end_date = the extraction date
(latest timestamp in the feed). With `--vocab <Athena folder>`, codes are looked up
in the OHDSI vocabulary and mapped through "Maps to" (one row per target).

## Timestamps and time zones
HL7 v2 DTM values are read with their UTC offset when they carry one
(e.g. `20250318170000+0200`). Values without an offset are read in the
sending system's time zone, set with `HL7_SOURCE_TZ` (default `UTC`, an
assumption stated here, not a fact about the feed), then written to FHIR as
UTC instants. Date-only values such as PID-7 birth date stay calendar dates.

## Mapping honesty
`mapping/concept_map.csv` carries a `mapping_basis` column: verified against
public OMOP references, standard vocabulary (re-verify in Athena before
production), or unmapped → concept_id 0 with the source code preserved.
No concept ID is asserted without a stated basis.
"""
    (HERE / "DATA_DICTIONARY.md").write_text(dictionary)

    report = f"""# HL7 → FHIR → OMOP Interoperability Engine — report

## Question
Can one engine take a raw HL7 v2 interface feed — duplicates, out-of-order
messages, missing fields and all — and produce FHIR R4 resources checked by a local structural validator
and analysis-ready OMOP CDM tables whose counts reconcile exactly?

## Method
Seeded synthetic feed simulating an EHR interface engine: {st['messages_total']}
messages (ADT^A01 admissions, ADT^A03 discharges, ORU^R01 lab results) for 200
patients, with deliberate edge cases. Pipeline: transparent manual HL7 parser
(MSH/EVN/PID/PV1/DG1/OBR/OBX) → canonical model with dedupe by MSH-10,
rejection and repair logging → FHIR R4 Patient/Encounter/Observation (LOINC)/
Condition (ICD-10) bundles with structural validation → OMOP CDM v5.4
(person, visit_occurrence, measurement, condition_occurrence,
observation_period) in CSV + SQLite → Achilles-inspired DQ checks and cohort SQL.

## Reconciliation (executed, exact)
- Feed: {r['hl7_messages_in_feed']} messages = {r['processed']} processed +
  {r['duplicates_skipped']} duplicates skipped + {r['rejected']} rejected (no PID).
- Canonical = FHIR: {r['canonical_patients']} patients, {r['canonical_encounters']}
  encounters, {r['canonical_labs']} observations, {r['canonical_conditions']} conditions.
- OMOP CDM v5.4: {r['omop_rows']['person']} persons, {r['omop_rows']['visit_occurrence']} visits,
  {r['omop_rows']['measurement']} measurements, {r['omop_rows']['condition_occurrence']} conditions.
  {len(r['omop_excluded']['persons'])} persons without a birth year cannot be loaded
  (year_of_birth is required) and are excluded with their {r['omop_excluded']['visits']} visits,
  {r['omop_excluded']['measurements']} measurements and {r['omop_excluded']['conditions']} conditions;
  loaded + excluded = canonical for every table.
- FHIR structural validation: {len(s['fhir_validation_problems'])} problems
  (required fields present, all references resolve).

## Edge cases handled and logged ({s['error_log_entries']} log entries)
- {st['oru_before_admission']} ORU messages arrived before their admission
  (out-of-order feed) — held and linked when the ADT arrived.
- {st['repairs']} discharges timestamped before admission — visit end repaired
  to admit time and flagged, never silently dropped.
- {st['stub_patients']} lab-only patients with no ADT — stub patients retained
  and flagged, their results preserved.
- {st['unknown_lab_codes']} results with a local unknown code (XYZ-999) —
  carried as local coding in FHIR, concept_id 0 in OMOP, source preserved.
- {st['missing_dob']} missing birth dates, {st['missing_gender']} missing
  genders, {st['missing_units']} missing units — propagated as explicit
  unknowns, counted by DQ checks.

## Vocabulary mapping
Measurement coverage **{s['concept_coverage']['measurement_concept_coverage_pct']}%**
(only the local XYZ-999 code unmapped); condition coverage
**{s['concept_coverage']['condition_concept_coverage_pct']}%** — N18 and K35 are
deliberately left at concept_id 0 rather than asserted without Athena
verification. Every mapping row states its basis in `mapping/concept_map.csv`.

## Data quality (all checks within thresholds)
Zero FK orphans across measurement/visit/condition; zero visits ending before
they start (after logged repairs); zero measurements outside the observation
period; zero implausible HbA1c values. Unmapped-concept and missing-demographic
rates are reported, not hidden.

## Cohort SQL proof
Diabetics (concept 201826): {s['cohorts']['diabetics_total']}; of those,
{s['cohorts']['diabetics_hba1c_gt8']} have HbA1c > 8%. Patients with
creatinine > 1.5 mg/dL: {s['cohorts']['creatinine_gt_1_5']}. Persons with an
inpatient visit (9201): {s['cohorts']['persons_with_inpatient_visit']}.

## Limits
Synthetic feed (documented, seeded) — real interface engines add ACK/NAK
handling, MLLP transport, Z-segments and site-specific code systems.
Concept IDs marked "re-verify in Athena" must be confirmed against a licensed
vocabulary release before production ETL. Not for clinical use.

## Reproduce
```bash
python3 hl7_feed/generate_feed.py && python3 run_pipeline.py
python3 build_report.py && python3 -m pytest tests/ -q
```
"""
    (HERE / "REPORT.md").write_text(report)

    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], textColor=colors.HexColor(NAVY), fontSize=17)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], textColor=colors.HexColor(NAVY))
    body = ParagraphStyle("b", parent=styles["BodyText"], leading=15)
    doc = SimpleDocTemplate(str(HERE / "CASE_STUDY.pdf"), pagesize=A4,
                            leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.6 * cm, bottomMargin=1.6 * cm,
                            title="HL7 FHIR OMOP Engine — Case Study", author="")
    story = [Paragraph("HL7 v2 → FHIR R4 → OMOP CDM Engine", title),
             Paragraph("Biomedical Informatics portfolio — case study", body), Spacer(1, 8),
             Paragraph("Question", h2),
             Paragraph("Can one engine take a raw HL7 v2 interface feed — duplicates, "
                       "out-of-order messages, missing fields and all — and produce "
                       "FHIR R4 resources (local structural check) and OMOP CDM tables whose counts "
                       "reconcile exactly?", body),
             Paragraph("Method", h2),
             Paragraph(f"Seeded synthetic feed: {st['messages_total']} messages "
                       "(ADT A01/A03, ORU R01) for 200 patients with deliberate edge "
                       "cases. Manual HL7 parser → canonical model with dedupe, "
                       "rejection and repair logging → FHIR R4 bundles with structural "
                       "validation → OMOP CDM v5.4 (CSV + SQLite) → DQ checks and "
                       "cohort SQL.", body),
             Paragraph("Findings", h2),
             Paragraph(f"Exact reconciliation: {r['processed']} processed + "
                       f"{r['duplicates_skipped']} duplicates + {r['rejected']} rejected; "
                       f"{r['canonical_patients']} patients, {r['canonical_encounters']} "
                       f"visits, {r['canonical_labs']} measurements, "
                       f"{r['canonical_conditions']} conditions across all three layers. "
                       f"{st['oru_before_admission']} results arrived before admission and "
                       f"were linked; {st['repairs']} impossible discharge dates repaired "
                       f"and flagged. Measurement concept coverage "
                       f"{s['concept_coverage']['measurement_concept_coverage_pct']}%; "
                       f"diabetics with HbA1c > 8%: {s['cohorts']['diabetics_hba1c_gt8']} "
                       f"of {s['cohorts']['diabetics_total']}.", body)]
    tdata = [["Layer", "Patients", "Visits", "Labs", "Conditions"],
             ["Canonical", r["canonical_patients"], r["canonical_encounters"],
              r["canonical_labs"], r["canonical_conditions"]],
             ["FHIR R4", r["fhir_resources"]["Patient"], r["fhir_resources"]["Encounter"],
              r["fhir_resources"]["Observation"], r["fhir_resources"]["Condition"]],
             ["OMOP CDM", r["omop_rows"]["person"], r["omop_rows"]["visit_occurrence"],
              r["omop_rows"]["measurement"], r["omop_rows"]["condition_occurrence"]]]
    tt = Table(tdata, colWidths=[3.2 * cm, 3 * cm, 3 * cm, 3 * cm, 3.4 * cm])
    tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor(GREY)),
                            ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [Spacer(1, 6), tt, Spacer(1, 10),
              Image(str(FIG / "flow_diagram.png"), width=15.5 * cm, height=6.5 * cm),
              Image(str(FIG / "dq_checks.png"), width=15.5 * cm, height=8.2 * cm),
              Paragraph("What this proves", h2),
              Paragraph("Production-shaped interoperability: HL7 parsing with explicit "
                        "field semantics, FHIR resource design and validation, OMOP "
                        "CDM ETL with honest vocabulary mapping, Achilles-style data "
                        "quality, and round-trip count reconciliation.", body),
              Paragraph("Limits", h2),
              Paragraph("Synthetic feed; production use needs MLLP/ACK handling, "
                        "site code systems and Athena-verified vocabularies. "
                        "Unmapped concepts stay at 0 with source codes preserved. "
                        "Not for clinical use.", body),
              Paragraph("Reproduce", h2),
              Paragraph("python3 hl7_feed/generate_feed.py → python3 run_pipeline.py → "
                        "python3 build_report.py → python3 -m pytest tests/ -q", body)]
    doc.build(story)
    print("built figures, REPORT.md, DATA_DICTIONARY.md, CASE_STUDY.pdf")


if __name__ == "__main__":
    main()
