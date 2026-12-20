# Data dictionary — HL7 → FHIR → OMOP field mapping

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
