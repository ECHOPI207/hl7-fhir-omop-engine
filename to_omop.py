"""FHIR canonical model → OMOP CDM v5.4 tables (CSV + SQLite)."""
import csv
import sqlite3
from pathlib import Path

HERE = Path(__file__).parent

# OMOP CDM v5.4 uses the consolidated "Type Concept" vocabulary; the older
# Visit/Condition/Meas/Obs Period Type concepts (38000280, 5001, 44814724) are
# deprecated. 32817 = "EHR". Re-verify in Athena with each vocabulary release.
EHR_TYPE_CONCEPT_ID = 32817


def load_concept_map(path=HERE / "mapping" / "concept_map.csv"):
    m = {}
    with open(path) as fh:
        for row in csv.DictReader(fh):
            m[(row["source_vocabulary"], row["source_code"])] = row
    return m


def concept(m, vocab, code):
    row = m.get((vocab, code))
    return int(row["omop_concept_id"]) if row else 0


def build_omop(patients, encounters, labs, conditions, concept_map):
    person_ids = {mrn: i for i, mrn in enumerate(sorted(patients), 1)}
    visit_ids = {v: i for i, v in enumerate(sorted(encounters), 1)}

    person, period = [], []
    events_by_person = {}
    for mrn, p in patients.items():
        pid = person_ids[mrn]
        dob = p["birth_date"]
        person.append({
            "person_id": pid,
            "gender_concept_id": {"male": 8507, "female": 8532}.get(p["gender"], 0),
            "year_of_birth": int(dob[:4]) if dob else "",
            "month_of_birth": int(dob[5:7]) if dob else "",
            "day_of_birth": int(dob[8:10]) if dob else "",
            "birth_datetime": dob or "",
            "race_concept_id": 0, "ethnicity_concept_id": 0,
            "location_id": "", "provider_id": "", "care_site_id": "",
            "person_source_value": mrn,
            "gender_source_value": p["gender"],
            "gender_source_concept_id": 0,
            "race_source_value": "", "race_source_concept_id": 0,
            "ethnicity_source_value": "", "ethnicity_source_concept_id": 0})
    for e in encounters.values():
        events_by_person.setdefault(e["mrn"], []).append(e["admit"])
        if e["discharge"]:
            events_by_person[e["mrn"]].append(e["discharge"])
    for l in labs:
        if l["when"]:
            events_by_person.setdefault(l["mrn"], []).append(l["when"])
    for mrn, pid in person_ids.items():
        dates = [d for d in events_by_person.get(mrn, []) if d]
        if dates:
            period.append({
                "observation_period_id": pid, "person_id": pid,
                "observation_period_start_date": min(dates).date().isoformat(),
                "observation_period_end_date": max(dates).date().isoformat(),
                "period_type_concept_id": EHR_TYPE_CONCEPT_ID})

    visit = []
    for v, e in encounters.items():
        visit.append({
            "visit_occurrence_id": visit_ids[v], "person_id": person_ids[e["mrn"]],
            "visit_concept_id": 9201,
            "visit_start_date": e["admit"].date().isoformat() if e["admit"] else "",
            "visit_start_datetime": e["admit"].isoformat() if e["admit"] else "",
            "visit_end_date": e["discharge"].date().isoformat() if e["discharge"] else "",
            "visit_end_datetime": e["discharge"].isoformat() if e["discharge"] else "",
            "visit_type_concept_id": EHR_TYPE_CONCEPT_ID,
            "provider_id": "", "care_site_id": "",
            "visit_source_value": v, "visit_source_concept_id": 0,
            "admitting_source_concept_id": 0, "admitting_source_value": "",
            "discharge_to_concept_id": 0, "discharge_to_source_value": "",
            "preceding_visit_occurrence_id": ""})

    measurement = []
    for i, l in enumerate(labs, 1):
        measurement.append({
            "measurement_id": i, "person_id": person_ids[l["mrn"]],
            "measurement_concept_id": concept(concept_map, "LOINC", l["code"]),
            "measurement_date": l["when"].date().isoformat() if l["when"] else "",
            "measurement_datetime": l["when"].isoformat() if l["when"] else "",
            "measurement_time": "", "measurement_type_concept_id": EHR_TYPE_CONCEPT_ID,
            "operator_concept_id": 0, "value_as_number": l["value"],
            "value_as_concept_id": 0,
            "unit_concept_id": concept(concept_map, "UCUM", l["unit"]) if l["unit"] else 0,
            "range_low": "", "range_high": "",
            "provider_id": "",
            "visit_occurrence_id": visit_ids.get(l["visit"], "") if l["visit"] else "",
            "visit_detail_id": "",
            "measurement_source_value": l["code"],
            "measurement_source_concept_id": 0,
            "unit_source_value": l["unit"],
            "unit_source_concept_id": 0,
            "value_source_value": "", "measurement_event_id": "",
            "meas_event_field_concept_id": 0})

    condition = []
    for i, c in enumerate(conditions, 1):
        condition.append({
            "condition_occurrence_id": i, "person_id": person_ids[c["mrn"]],
            "condition_concept_id": concept(concept_map, "ICD10CM", c["code"]),
            "condition_start_date": c["recorded"].date().isoformat() if c["recorded"] else "",
            "condition_start_datetime": c["recorded"].isoformat() if c["recorded"] else "",
            "condition_end_date": "", "condition_end_datetime": "",
            "condition_type_concept_id": EHR_TYPE_CONCEPT_ID,
            "stop_reason": "", "provider_id": "",
            "visit_occurrence_id": visit_ids.get(c["visit"], "") if c["visit"] else "",
            "visit_detail_id": "",
            "condition_source_value": c["code"],
            "condition_source_concept_id": 0,
            "condition_status_source_value": "A",
            "condition_status_concept_id": 0})

    return {"person": person, "visit_occurrence": visit,
            "measurement": measurement, "condition_occurrence": condition,
            "observation_period": period}


def write_omop(tables, out_dir=HERE / "omop"):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        if not rows:
            continue
        with open(out / f"{name}.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
    con = sqlite3.connect(out / "omop.db")
    for name, rows in tables.items():
        if not rows:
            continue
        cols = list(rows[0].keys())
        con.execute(f"DROP TABLE IF EXISTS {name}")
        con.execute(f"CREATE TABLE {name} ({', '.join(c + ' TEXT' for c in cols)})")
        con.executemany(
            f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})",
            [[str(r[c]) for c in cols] for r in rows])
    con.commit(); con.close()
