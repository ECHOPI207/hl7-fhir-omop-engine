# ADR-0003: OMOP CDM v5.4 load rules — required fields, exclusions, no guessed concepts

**Status:** accepted · 2026-12-20

## Context
CDM v5.4 makes `year_of_birth` and `visit_end_date` required, and source codes must map to standard concepts. Guessing a concept ID gives wrong cohorts that look right.

## Decision
- Tables are typed SQLite STRICT tables from `omop_ddl.sql` with the v5.4 names and NOT NULL flags.
- Persons without a birth year are excluded with their records, and counted, so loaded + excluded = canonical.
- Open visits end at the extraction date (the latest timestamp in the feed).
- A code with no verified mapping gets concept 0 with the source value kept. With the Athena vocabulary (`--vocab`), source concepts are filled and "Maps to" is followed, one row per target.

## Consequences
- The OMOP output can be loaded into any v5.4 database and passes the required-field rules.
- Coverage numbers are honest: unmapped codes stay visible as concept 0.
