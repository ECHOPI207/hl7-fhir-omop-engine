-- OMOP CDM v5.4 tables used by this engine, as typed SQLite STRICT tables.
-- Field names, order, types and required (NOT NULL) flags follow the CDM v5.4
-- specification (https://ohdsi.github.io/CommonDataModel/cdm54.html).
-- SQLite has no DATE type: dates are ISO-8601 TEXT (YYYY-MM-DD, datetimes
-- YYYY-MM-DDTHH:MM:SS). Vocabulary tables are not created here; see vocab.py.

CREATE TABLE person (
    person_id                    INTEGER NOT NULL PRIMARY KEY,
    gender_concept_id            INTEGER NOT NULL,
    year_of_birth                INTEGER NOT NULL,
    month_of_birth               INTEGER,
    day_of_birth                 INTEGER,
    birth_datetime               TEXT,
    race_concept_id              INTEGER NOT NULL,
    ethnicity_concept_id         INTEGER NOT NULL,
    location_id                  INTEGER,
    provider_id                  INTEGER,
    care_site_id                 INTEGER,
    person_source_value          TEXT,
    gender_source_value          TEXT,
    gender_source_concept_id     INTEGER,
    race_source_value            TEXT,
    race_source_concept_id       INTEGER,
    ethnicity_source_value       TEXT,
    ethnicity_source_concept_id  INTEGER
) STRICT;

CREATE TABLE observation_period (
    observation_period_id          INTEGER NOT NULL PRIMARY KEY,
    person_id                      INTEGER NOT NULL REFERENCES person (person_id),
    observation_period_start_date  TEXT NOT NULL,
    observation_period_end_date    TEXT NOT NULL,
    period_type_concept_id         INTEGER NOT NULL
) STRICT;

CREATE TABLE visit_occurrence (
    visit_occurrence_id            INTEGER NOT NULL PRIMARY KEY,
    person_id                      INTEGER NOT NULL REFERENCES person (person_id),
    visit_concept_id               INTEGER NOT NULL,
    visit_start_date               TEXT NOT NULL,
    visit_start_datetime           TEXT,
    visit_end_date                 TEXT NOT NULL,
    visit_end_datetime             TEXT,
    visit_type_concept_id          INTEGER NOT NULL,
    provider_id                    INTEGER,
    care_site_id                   INTEGER,
    visit_source_value             TEXT,
    visit_source_concept_id        INTEGER,
    admitted_from_concept_id       INTEGER,
    admitted_from_source_value     TEXT,
    discharged_to_concept_id       INTEGER,
    discharged_to_source_value     TEXT,
    preceding_visit_occurrence_id  INTEGER
) STRICT;

CREATE TABLE condition_occurrence (
    condition_occurrence_id        INTEGER NOT NULL PRIMARY KEY,
    person_id                      INTEGER NOT NULL REFERENCES person (person_id),
    condition_concept_id           INTEGER NOT NULL,
    condition_start_date           TEXT NOT NULL,
    condition_start_datetime       TEXT,
    condition_end_date             TEXT,
    condition_end_datetime         TEXT,
    condition_type_concept_id      INTEGER NOT NULL,
    condition_status_concept_id    INTEGER,
    stop_reason                    TEXT,
    provider_id                    INTEGER,
    visit_occurrence_id            INTEGER REFERENCES visit_occurrence (visit_occurrence_id),
    visit_detail_id                INTEGER,
    condition_source_value         TEXT,
    condition_source_concept_id    INTEGER,
    condition_status_source_value  TEXT
) STRICT;

CREATE TABLE measurement (
    measurement_id                 INTEGER NOT NULL PRIMARY KEY,
    person_id                      INTEGER NOT NULL REFERENCES person (person_id),
    measurement_concept_id         INTEGER NOT NULL,
    measurement_date               TEXT NOT NULL,
    measurement_datetime           TEXT,
    measurement_time               TEXT,
    measurement_type_concept_id    INTEGER NOT NULL,
    operator_concept_id            INTEGER,
    value_as_number                REAL,
    value_as_concept_id            INTEGER,
    unit_concept_id                INTEGER,
    range_low                      REAL,
    range_high                     REAL,
    provider_id                    INTEGER,
    visit_occurrence_id            INTEGER REFERENCES visit_occurrence (visit_occurrence_id),
    visit_detail_id                INTEGER,
    measurement_source_value       TEXT,
    measurement_source_concept_id  INTEGER,
    unit_source_value              TEXT,
    unit_source_concept_id         INTEGER,
    value_source_value             TEXT,
    measurement_event_id           INTEGER,
    meas_event_field_concept_id    INTEGER
) STRICT;
