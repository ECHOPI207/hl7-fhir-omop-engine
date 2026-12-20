# HL7 → FHIR → OMOP Interoperability Engine — report

## Question
Can one engine take a raw HL7 v2 interface feed — duplicates, out-of-order
messages, missing fields and all — and produce FHIR R4 resources checked by a local structural validator
and analysis-ready OMOP CDM tables whose counts reconcile exactly?

## Method
Seeded synthetic feed simulating an EHR interface engine: 773
messages (ADT^A01 admissions, ADT^A03 discharges, ORU^R01 lab results) for 200
patients, with deliberate edge cases. Pipeline: transparent manual HL7 parser
(MSH/EVN/PID/PV1/DG1/OBR/OBX) → canonical model with dedupe by MSH-10,
rejection and repair logging → FHIR R4 Patient/Encounter/Observation (LOINC)/
Condition (ICD-10) bundles with structural validation → OMOP CDM v5.4
(person, visit_occurrence, measurement, condition_occurrence,
observation_period) in CSV + SQLite → Achilles-inspired DQ checks and cohort SQL.

## Reconciliation (executed, exact)
- Feed: 773 messages = 763 processed +
  8 duplicates skipped + 2 rejected (no PID).
- Canonical = FHIR: 203 patients, 200
  encounters, 926 observations, 200 conditions.
- OMOP CDM v5.4: 201 persons, 198 visits,
  916 measurements, 198 conditions.
  2 persons without a birth year cannot be loaded
  (year_of_birth is required) and are excluded with their 2 visits,
  10 measurements and 2 conditions;
  loaded + excluded = canonical for every table.
- FHIR structural validation: 0 problems
  (required fields present, all references resolve).

## Edge cases handled and logged (236 log entries)
- 102 ORU messages arrived before their admission
  (out-of-order feed) — held and linked when the ADT arrived.
- 3 discharges timestamped before admission — visit end repaired
  to admit time and flagged, never silently dropped.
- 3 lab-only patients with no ADT — stub patients retained
  and flagged, their results preserved.
- 7 results with a local unknown code (XYZ-999) —
  carried as local coding in FHIR, concept_id 0 in OMOP, source preserved.
- 2 missing birth dates, 2 missing
  genders, 3 missing units — propagated as explicit
  unknowns, counted by DQ checks.

## Vocabulary mapping
Measurement coverage **99.24%**
(only the local XYZ-999 code unmapped); condition coverage
**76.26%** — N18 and K35 are
deliberately left at concept_id 0 rather than asserted without Athena
verification. Every mapping row states its basis in `mapping/concept_map.csv`.

## Data quality (all checks within thresholds)
Zero FK orphans across measurement/visit/condition; zero visits ending before
they start (after logged repairs); zero measurements outside the observation
period; zero implausible HbA1c values. Unmapped-concept and missing-demographic
rates are reported, not hidden.

## Cohort SQL proof
Diabetics (concept 201826): 50; of those,
23 have HbA1c > 8%. Patients with
creatinine > 1.5 mg/dL: 11. Persons with an
inpatient visit (9201): 198.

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
