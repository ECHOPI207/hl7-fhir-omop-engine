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
| Encounter (IMP) | visit_occurrence (visit_concept_id 9201, type 38000280) |
| Observation | measurement (LOINC→concept via mapping/concept_map.csv, unit→UCUM concept, source values preserved) |
| Condition | condition_occurrence (ICD-10→SNOMED concept where asserted; 0 + source preserved where not) |
| min/max event dates | observation_period (period_type_concept_id 44814724) |

## Mapping honesty
`mapping/concept_map.csv` carries a `mapping_basis` column: verified against
public OMOP references, standard vocabulary (re-verify in Athena before
production), or unmapped → concept_id 0 with the source code preserved.
No concept ID is asserted without a stated basis.
