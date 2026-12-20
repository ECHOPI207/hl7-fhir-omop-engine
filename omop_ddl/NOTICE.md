# OHDSI OMOP CDM v5.4 DDL (PostgreSQL)

The four SQL files in `postgresql/` are copied unchanged from the OHDSI
CommonDataModel repository, licensed under the Apache License 2.0:

- Source: https://github.com/OHDSI/CommonDataModel/tree/b90ae94430e9a266891890a549ac188137fd7f00/inst/ddl/5.4/postgresql
- Commit: `b90ae94430e9a266891890a549ac188137fd7f00` (main, 2026-12-20)

`omop_postgres.py` replaces `@cdmDatabaseSchema` with the target schema at load
time. One addition is made there, not in these files: the primary-key script has
no key on `VOCABULARY`, while the constraints script references
`vocabulary(vocabulary_id)`, which PostgreSQL refuses without a unique key. The
loader adds `xpk_vocabulary` before applying the foreign keys.
