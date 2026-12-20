# ADR-0004: OMOP on PostgreSQL with OHDSI's own DDL, keys and DQD

**Status:** accepted · 2026-12-20

## Context
The SQLite STRICT tables check types and NOT NULL flags, but they are a hand-written copy of the CDM. OHDSI tools (ATLAS, Achilles, the Data Quality Dashboard) run on PostgreSQL and other servers against the official DDL, with the vocabulary loaded beside the clinical tables.

## Decision
- Load into PostgreSQL with OHDSI's v5.4 DDL, primary keys, indices and foreign keys, copied unchanged at a pinned commit.
- Load the Athena download into the same schema and apply the foreign keys only when a vocabulary is present, so every concept id the engine writes must exist.
- Check each concept column for existence, validity, standard status and domain, and run the OHDSI Data Quality Dashboard on the result.
- In CI, use the synthetic fixture vocabulary: it proves the load, keys and DQD run end to end. Results that say something about the mappings come only from a run with the real Athena vocabulary.

## Consequences
- A concept id that does not exist, is retired, is non-standard or is in the wrong domain fails the load report and CI.
- The real Athena vocabulary cannot be committed (size and licence terms), so that run is done locally and its report is committed with the vocabulary version it used.
