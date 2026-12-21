"""Canonical model → OMOP CDM v5.4 tables (CSV + typed SQLite).

Concept lookup goes through a vocabulary object (see vocab.py): the OHDSI
Athena vocabulary when it is available, otherwise mapping/concept_map.csv.
Rows follow the CDM v5.4 required fields (omop_ddl.sql):
  - a person without a year of birth cannot be loaded (year_of_birth is
    required); such persons and their events are excluded and counted, so the
    reconciliation still closes
  - a visit that is still open at extraction gets visit_end_date = the
    extraction date (the latest timestamp in the feed), as CDM conventions ask
"""
import csv
import sqlite3
from pathlib import Path

from to_fhir import UCUM_CODE, patient_class
from vocab import CsvConceptMap

HERE = Path(__file__).parent

# OMOP CDM v5.4 uses the consolidated "Type Concept" vocabulary; the older
# Visit/Condition/Meas/Obs Period Type concepts (38000280, 5001, 44814724) are
# deprecated. 32817 = "EHR". Re-verify in Athena with each vocabulary release.
EHR_TYPE_CONCEPT_ID = 32817


class OmopTables(dict):
    """Table name -> rows, plus .excluded: what could not be loaded and why."""
    excluded = None


def load_concept_map(path=HERE / "mapping" / "concept_map.csv"):
    """Raw rows of the hand-curated concept map, keyed by (vocabulary, code)."""
    m = {}
    with open(path) as fh:
        for row in csv.DictReader(fh):
            m[(row["source_vocabulary"], row["source_code"])] = row
    return m


def _mapper(concept_map):
    if hasattr(concept_map, "standard"):
        return concept_map
    return CsvConceptMap(concept_map)


# HL7 table 0052 (DG1-6 diagnosis type) -> names of OMOP Condition Status
# concepts, looked up in the Athena vocabulary (no ids hard-coded).
CONDITION_STATUS_NAMES = {
    "A": ["Admitting diagnosis", "Admission diagnosis"],
    "W": ["Working diagnosis", "Preliminary diagnosis"],
    "F": ["Final diagnosis", "Discharge diagnosis"],
}


def _ucum(unit):
    """HL7 v2 unit as sent -> UCUM code for the vocabulary lookup (10^9/L -> 10*9/L)."""
    return UCUM_CODE.get(unit, unit)


def _d(dt):
    return dt.date().isoformat() if dt else None


def _dt(dt):
    return dt.isoformat() if dt else None


def build_omop(patients, encounters, labs, conditions, concept_map):
    vocab = _mapper(concept_map)
    excluded_mrns = {mrn for mrn, p in patients.items() if not p["birth_date"]}
    loaded = {mrn: p for mrn, p in patients.items() if mrn not in excluded_mrns}
    person_ids = {mrn: i for i, mrn in enumerate(sorted(loaded), 1)}
    kept_encounters = {v: e for v, e in encounters.items() if e["mrn"] in person_ids}
    visit_ids = {v: i for i, v in enumerate(sorted(kept_encounters), 1)}
    kept_labs = [l for l in labs if l["mrn"] in person_ids]
    kept_conditions = [c for c in conditions if c["mrn"] in person_ids]

    stamps = ([e["admit"] for e in encounters.values()] + [e["discharge"] for e in encounters.values()]
              + [l["when"] for l in labs] + [c["recorded"] for c in conditions])
    extraction = max((s for s in stamps if s), default=None)

    tables = OmopTables()
    person, period, events_by_person = [], [], {}
    for mrn, p in loaded.items():
        dob = p["birth_date"]
        person.append({
            "person_id": person_ids[mrn],
            "gender_concept_id": {"male": 8507, "female": 8532}.get(p["gender"], 0),
            "year_of_birth": int(dob[:4]),
            "month_of_birth": int(dob[5:7]),
            "day_of_birth": int(dob[8:10]),
            "birth_datetime": f"{dob}T00:00:00",
            "race_concept_id": 0, "ethnicity_concept_id": 0,
            "location_id": None, "provider_id": None, "care_site_id": None,
            "person_source_value": mrn,
            "gender_source_value": p["gender"],
            "gender_source_concept_id": 0,
            "race_source_value": None, "race_source_concept_id": 0,
            "ethnicity_source_value": None, "ethnicity_source_concept_id": 0})

    visit, open_visits = [], 0
    for v, e in kept_encounters.items():
        events_by_person.setdefault(e["mrn"], []).append(e["admit"])
        end = e["discharge"]
        if end:
            events_by_person[e["mrn"]].append(end)
        else:
            open_visits += 1
            events_by_person[e["mrn"]].append(extraction)   # observation period covers the visit
        visit.append({
            "visit_occurrence_id": visit_ids[v], "person_id": person_ids[e["mrn"]],
            "visit_concept_id": patient_class(e)[2],
            "visit_start_date": _d(e["admit"]),
            "visit_start_datetime": _dt(e["admit"]),
            "visit_end_date": _d(end) if end else _d(extraction),
            "visit_end_datetime": _dt(end),
            "visit_type_concept_id": EHR_TYPE_CONCEPT_ID,
            "provider_id": None, "care_site_id": None,
            "visit_source_value": v, "visit_source_concept_id": 0,
            "admitted_from_concept_id": (vocab.standard("UB04_ORIGIN", e["admit_source"])[0]
                                         if e.get("admit_source") else 0),
            "admitted_from_source_value": e.get("admit_source"),
            "discharged_to_concept_id": (vocab.standard("UB04_DISCHARGE", e["discharge_disposition"])[0]
                                         if e.get("discharge_disposition") else 0),
            "discharged_to_source_value": e.get("discharge_disposition"),
            "preceding_visit_occurrence_id": None})

    measurement = []
    for i, l in enumerate(kept_labs, 1):
        if l["when"]:
            events_by_person.setdefault(l["mrn"], []).append(l["when"])
        measurement.append({
            "measurement_id": i, "person_id": person_ids[l["mrn"]],
            "measurement_concept_id": vocab.standard("LOINC", l["code"])[0],
            "measurement_date": _d(l["when"]),
            "measurement_datetime": _dt(l["when"]),
            "measurement_time": None, "measurement_type_concept_id": EHR_TYPE_CONCEPT_ID,
            "operator_concept_id": 0, "value_as_number": l["value"],
            "value_as_concept_id": 0,
            "unit_concept_id": vocab.standard("UCUM", _ucum(l["unit"]))[0] if l["unit"] else 0,
            "range_low": None, "range_high": None,
            "provider_id": None,
            "visit_occurrence_id": visit_ids.get(l["visit"]) if l["visit"] else None,
            "visit_detail_id": None,
            "measurement_source_value": l["code"],
            "measurement_source_concept_id": vocab.source("LOINC", l["code"]),
            "unit_source_value": l["unit"] or None,
            "unit_source_concept_id": vocab.source("UCUM", _ucum(l["unit"])) if l["unit"] else 0,
            "value_source_value": None, "measurement_event_id": None,
            "meas_event_field_concept_id": 0})

    condition, n = [], 0
    for c in kept_conditions:
        # One source code can "Maps to" several standard concepts: one row each.
        dx_vocab = c.get("vocabulary", "ICD10CM")
        for target in vocab.standard(dx_vocab, c["code"]):
            n += 1
            condition.append({
                "condition_occurrence_id": n, "person_id": person_ids[c["mrn"]],
                "condition_concept_id": target,
                "condition_start_date": _d(c["recorded"]),
                "condition_start_datetime": _dt(c["recorded"]),
                "condition_end_date": None, "condition_end_datetime": None,
                "condition_type_concept_id": EHR_TYPE_CONCEPT_ID,
                "condition_status_concept_id": (
                    vocab.named("CONDITION_STATUS", CONDITION_STATUS_NAMES.get(c.get("diagnosis_type"), []))
                    if c.get("diagnosis_type") else 0),
                "stop_reason": None, "provider_id": None,
                "visit_occurrence_id": visit_ids.get(c["visit"]) if c["visit"] else None,
                "visit_detail_id": None,
                "condition_source_value": c["code"],
                "condition_source_concept_id": vocab.source(dx_vocab, c["code"]),
                "condition_status_source_value": c.get("diagnosis_type")})

    for mrn, pid in person_ids.items():
        dates = [d for d in events_by_person.get(mrn, []) if d]
        if dates:
            period.append({
                "observation_period_id": pid, "person_id": pid,
                "observation_period_start_date": min(dates).date().isoformat(),
                "observation_period_end_date": max(dates).date().isoformat(),
                "period_type_concept_id": EHR_TYPE_CONCEPT_ID})

    tables.update({"person": person, "visit_occurrence": visit,
                   "measurement": measurement, "condition_occurrence": condition,
                   "observation_period": period})
    tables.excluded = {
        "reason": "year_of_birth is required in CDM v5.4; PID-7 missing",
        "persons": sorted(excluded_mrns),
        "visits": len(encounters) - len(kept_encounters),
        "measurements": len(labs) - len(kept_labs),
        "conditions": len(conditions) - len(kept_conditions),
        "condition_sources_loaded": len(kept_conditions),
        "open_visits_ended_at_extraction": open_visits,
        "extraction_date": _d(extraction),
        "vocabulary": vocab.name,
    }
    return tables


def write_omop(tables, out_dir=HERE / "omop", ddl=HERE / "omop_ddl.sql"):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        if not rows:
            continue
        with open(out / f"{name}.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows([{k: ("" if v is None else v) for k, v in r.items()} for r in rows])
    db = out / "omop.db"
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(Path(ddl).read_text())
    for name in ("person", "visit_occurrence", "observation_period",
                 "condition_occurrence", "measurement"):
        rows = tables.get(name) or []
        if not rows:
            continue
        cols = list(rows[0].keys())
        con.executemany(
            f"INSERT INTO {name} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [[r[c] for c in cols] for r in rows])
    con.commit()
    con.close()
