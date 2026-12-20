# Run with the real OHDSI Athena vocabulary (2026-12-20)

Local run of `docker-compose.omop.yml` at commit `4eb3b1a` with an Athena download,
vocabulary version **v5.0 29-AUG-26** (10,185,588 concepts, 54,475,934 relationships).
The two JSON files here are that run's `omop/postgres_load_report.json` and
`omop/dqd/dqd_summary.json`.

- PostgreSQL 16, OHDSI CDM v5.4 DDL: primary keys, indices and all foreign keys applied.
- Concept checks: 12 of 12 pass (no missing, invalid, non-standard or wrong-domain concept).
- Every condition maps to a standard SNOMED concept through Athena "Maps to" (198 of 198);
  909 of 916 measurements map; the 7 left are the local test code `XYZ-999`.
- OHDSI DQD v2.9.1: 2,331 of 2,340 checks pass (99.62%); 0 conformance and 0 plausibility
  failures. The 9 failures are completeness:
  - 4 tables the feed has no data for (drug exposure, procedure, observation, drug era);
  - 3 fields not mapped yet (condition status, admitted from, discharged to);
  - 151 measurements without a unit concept: 148 sent as `10^9/L`, and 3 with no unit.
    The engine now looks units up as UCUM (`10*9/L`) after this run; the 3 stay unmapped;
  - 1 local source value (`XYZ-999`) with no concept.

Athena ships CPT4 concepts without names (CPT4 is licensed through UMLS), while
CONCEPT_RELATIONSHIP refers to them. For this run the 18,403 rows of CONCEPT_CPT4.csv were
added to CONCEPT with the placeholder name `'CPT4 ' || concept_code` so that every foreign
key holds; `omop_postgres.py` now does the same when that file is present.
