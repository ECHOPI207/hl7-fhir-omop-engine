"""HL7 v2 → canonical model → FHIR R4 resources, with an error/repair log."""
import csv
import html
import json
import re
from pathlib import Path

from hl7_parser import component, control_id, field, message_type, parse_message, parse_ts, split_feed

LOINC_SYSTEM = "http://loinc.org"
ICD10_SYSTEM = "http://hl7.org/fhir/sid/icd-10-cm"
SNOMED_SYSTEM = "http://snomed.info/sct"
# DG1-3.3 coding system (HL7 table 0396) -> (vocabulary label, FHIR system)
DIAGNOSIS_SYSTEMS = {"I10": ("ICD10CM", ICD10_SYSTEM), "I10C": ("ICD10CM", ICD10_SYSTEM),
                     "SCT": ("SNOMED", SNOMED_SYSTEM)}
# PV1-2 patient class -> (FHIR v3 ActCode, display, OMOP visit concept)
# 9201 Inpatient Visit, 9203 Emergency Room Visit
PATIENT_CLASS = {"I": ("IMP", "inpatient encounter", 9201),
                 "E": ("EMER", "emergency", 9203)}
LOINC_RE = re.compile(r"\d{1,7}-\d")
LOCAL_SYSTEM = "http://hospital.example/local-lab-codes"
FHIR_BASE = "http://hospital.example/fhir"  # gives each bundle entry a fullUrl


def _loinc_displays(path=Path(__file__).parent / "mapping" / "concept_map.csv"):
    """Official LOINC long common names, kept in the concept map."""
    with open(path) as fh:
        return {r["source_code"]: r["source_name"] for r in csv.DictReader(fh)
                if r["source_vocabulary"] == "LOINC"}


LOINC_DISPLAY = _loinc_displays()
UCUM_CODE = {"10^9/L": "10*9/L"}  # HL7 v2 senders write 10^9/L; UCUM writes 10*9/L
# The sending laboratory (MSH-4 "HOSP" in this feed) as the Observations' performer.
LAB_ORG = {"resourceType": "Organization", "id": "org-hosp-lab",
           "name": "Hospital laboratory (HL7 sending facility HOSP)"}


def patient_class(encounter):
    return PATIENT_CLASS.get(encounter.get("patient_class", "I"), PATIENT_CLASS["I"])


def is_loinc(code, coding_system=""):
    """A curated code, or one the sender marks LN that has LOINC's NNNNN-N form."""
    return code in KNOWN_LOINC or (coding_system == "LN" and bool(LOINC_RE.fullmatch(code)))


def narrative(r):
    """A short generated narrative, so each resource is readable without its codes."""
    rt = r["resourceType"]
    if rt == "Patient":
        name = " ".join(filter(None, [*(r.get("name") or [{}])[0].get("given", []),
                                      (r.get("name") or [{}])[0].get("family")]))
        text = (f"Patient {name or r['id']}, {r.get('gender', 'unknown')}, "
                f"born {r.get('birthDate', 'unknown')}")
    elif rt == "Encounter":
        period = r.get("period", {})
        text = f"Inpatient encounter {period.get('start', '?')} to {period.get('end', 'ongoing')}"
    elif rt == "Observation":
        q = r.get("valueQuantity", {})
        text = f"{r['code'].get('text', '')}: {q.get('value', '')} {q.get('unit', '')}".strip()
    elif rt == "Condition":
        text = f"Condition {r['code'].get('text', '')} ({r['code']['coding'][0]['code']})"
    else:
        text = r.get("name") or rt
    return {"status": "generated",
            "div": f'<div xmlns="http://www.w3.org/1999/xhtml">{html.escape(text)}</div>'}


# UB-04 codes in PV1-14 / PV1-36 -> FHIR R4 admit-source / discharge-disposition codes.
ADMIT_SOURCE_FHIR = {"1": "other", "2": "outp", "4": "hosp-trans"}
DISCHARGE_FHIR = {"01": "home", "03": "snf", "06": "home"}
KNOWN_LOINC = {"4548-4", "2345-7", "2160-0", "2951-2", "2823-3", "718-7",
               "6690-2", "2093-3"}


def iso(dt):
    """Naive UTC datetime (see hl7_parser.parse_ts) -> FHIR instant string."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def drop_none(d):
    """FHIR JSON forbids null: leave absent values out instead."""
    return {k: v for k, v in d.items() if v is not None}


def build_canonical(feed_text):
    """Return (patients, encounters, labs, conditions, log, stats).

    patients: mrn -> dict; encounters: visit -> dict; labs/conditions: lists.
    log: list of {level, control_id, issue} entries for every edge case.
    """
    patients, encounters, labs, conditions, log = {}, {}, [], [], []
    adt_patients = set()
    seen_control_ids = set()
    stats = {"messages_total": 0, "duplicates_skipped": 0, "rejected": 0,
             "repairs": 0, "stub_patients": 0, "unknown_lab_codes": 0,
             "missing_units": 0, "missing_dob": 0, "missing_gender": 0,
             "demographic_updates": 0, "patient_merges": 0, "corrected_results": 0}
    texts = split_feed(feed_text)
    stats["messages_total"] = len(texts)

    def ensure_patient(mrn, segments, cid, stub_ok=True):
        if mrn in patients:
            return patients[mrn]
        name = field(segments, "PID", 5)
        dob = parse_ts(field(segments, "PID", 7))
        gender = field(segments, "PID", 8)
        p = {"mrn": mrn, "family": component(name, 0), "given": component(name, 1),
             "birth_date": dob.date().isoformat() if dob else None,
             "gender": {"M": "male", "F": "female"}.get(gender, "unknown"),
             "stub": False}
        patients[mrn] = p
        if not dob:
            stats["missing_dob"] += 1
            log.append({"level": "warning", "control_id": cid,
                        "issue": f"PID-7 birth date missing for {mrn}"})
        if gender not in ("M", "F"):
            stats["missing_gender"] += 1
            log.append({"level": "warning", "control_id": cid,
                        "issue": f"PID-8 gender missing/unknown for {mrn}"})
        return p

    for text in texts:
        seg = parse_message(text)
        cid = control_id(seg)
        mtype = message_type(seg)
        if cid in seen_control_ids:
            stats["duplicates_skipped"] += 1
            log.append({"level": "info", "control_id": cid,
                        "issue": "duplicate control ID skipped"})
            continue
        seen_control_ids.add(cid)
        if "PID" not in seg:
            stats["rejected"] += 1
            log.append({"level": "error", "control_id": cid,
                        "issue": f"{mtype} rejected: PID segment missing"})
            continue
        mrn = component(field(seg, "PID", 3), 0)
        if not mrn:
            stats["rejected"] += 1
            log.append({"level": "error", "control_id": cid,
                        "issue": f"{mtype} rejected: PID-3 identifier missing"})
            continue

        if mtype in ("ADT^A01", "ADT^A03"):
            adt_patients.add(mrn)
        if mtype == "ADT^A01":
            ensure_patient(mrn, seg, cid)
            visit = field(seg, "PV1", 19)
            admit = parse_ts(field(seg, "PV1", 44)) or parse_ts(field(seg, "EVN", 2))
            encounters[visit] = {"visit": visit, "mrn": mrn, "admit": admit,
                                 "discharge": None,
                                 "location": component(field(seg, "PV1", 3), 0),
                                 "admit_source": component(field(seg, "PV1", 14), 0) or None,
                                 "discharge_disposition": None,
                                 "patient_class": field(seg, "PV1", 2) or "I",
                                 "repaired": False}
            for dg in seg.get("DG1", []):
                code = component(dg[3] if len(dg) > 3 else "", 0)
                disp = component(dg[3] if len(dg) > 3 else "", 1)
                dx_system = component(dg[3] if len(dg) > 3 else "", 2) or "I10"
                if code:
                    conditions.append({"mrn": mrn, "visit": visit, "code": code,
                                       "display": disp, "recorded": admit,
                                       "vocabulary": DIAGNOSIS_SYSTEMS.get(dx_system, ("ICD10CM", ""))[0],
                                       "diagnosis_type": (dg[6] if len(dg) > 6 else "") or None})
        elif mtype == "ADT^A03":
            ensure_patient(mrn, seg, cid)
            visit = field(seg, "PV1", 19)
            dis = parse_ts(field(seg, "PV1", 45)) or parse_ts(field(seg, "EVN", 2))
            enc = encounters.get(visit)
            if enc is None:
                enc = {"visit": visit, "mrn": mrn,
                       "admit": parse_ts(field(seg, "PV1", 44)),
                       "discharge": None, "location": "", "repaired": False,
                       "admit_source": component(field(seg, "PV1", 14), 0) or None,
                       "discharge_disposition": None}
                encounters[visit] = enc
                log.append({"level": "warning", "control_id": cid,
                            "issue": f"A03 without prior A01 for visit {visit}; encounter created from PV1"})
            if enc["admit"] and dis and dis < enc["admit"]:
                stats["repairs"] += 1
                enc["repaired"] = True
                log.append({"level": "warning", "control_id": cid,
                            "issue": f"out-of-order discharge for visit {visit}: "
                                     f"discharge {iso(dis)} before admit {iso(enc['admit'])}; "
                                     "visit end repaired to admit time"})
                dis = enc["admit"]
            enc["discharge"] = dis
            enc["discharge_disposition"] = component(field(seg, "PV1", 36), 0) or None
        elif mtype == "ADT^A08":
            # Update patient information: newest demographics win
            adt_patients.add(mrn)
            p = ensure_patient(mrn, seg, cid)
            name = field(seg, "PID", 5)
            dob = parse_ts(field(seg, "PID", 7))
            gender = field(seg, "PID", 8)
            if component(name, 0):
                p["family"], p["given"] = component(name, 0), component(name, 1)
            if dob:
                p["birth_date"] = dob.date().isoformat()
            if gender in ("M", "F"):
                p["gender"] = {"M": "male", "F": "female"}[gender]
            stats["demographic_updates"] += 1
            log.append({"level": "info", "control_id": cid,
                        "issue": f"A08 demographics updated for {mrn}"})
        elif mtype == "ADT^A40":
            # Merge patient: MRG-1 (prior MRN) is folded into PID-3 (surviving MRN)
            prior = component(field(seg, "MRG", 1), 0)
            if not prior or prior == mrn:
                stats["rejected"] += 1
                log.append({"level": "error", "control_id": cid,
                            "issue": "ADT^A40 rejected: MRG-1 prior identifier missing"})
                continue
            adt_patients.add(mrn)
            ensure_patient(mrn, seg, cid)
            patients.pop(prior, None)
            adt_patients.discard(prior)
            for e in encounters.values():
                if e["mrn"] == prior:
                    e["mrn"] = mrn
            for row in labs + conditions:
                if row["mrn"] == prior:
                    row["mrn"] = mrn
            stats["patient_merges"] += 1
            log.append({"level": "info", "control_id": cid,
                        "issue": f"A40 merged {prior} into {mrn}"})
        elif mtype == "ORU^R01":
            if mrn not in patients:
                ensure_patient(mrn, seg, cid)
                stats["oru_before_admission"] = stats.get("oru_before_admission", 0) + 1
                log.append({"level": "info", "control_id": cid,
                            "issue": f"ORU arrived before any ADT for {mrn} "
                                     "(out-of-order feed); patient held pending ADT"})
            visit = field(seg, "PV1", 19) or None
            last_lab = None
            for seg_name, obx in seg["_order"]:
                if seg_name == "NTE" and last_lab is not None:
                    note = component(obx[3] if len(obx) > 3 else "", 0)
                    if note:
                        last_lab.setdefault("notes", []).append(note)
                    continue
                if seg_name != "OBX":
                    continue
                last_lab = None

                def f(n, obx=obx):
                    return obx[n].strip() if len(obx) > n else ""
                code = component(f(3), 0)
                disp = component(f(3), 1)
                loinc = is_loinc(code, component(f(3), 2))
                try:
                    value = float(f(5))
                except ValueError:
                    log.append({"level": "error", "control_id": cid,
                                "issue": f"OBX value not numeric for {code}; result skipped"})
                    continue
                unit = f(6)
                if not unit:
                    stats["missing_units"] += 1
                    log.append({"level": "warning", "control_id": cid,
                                "issue": f"OBX-6 unit missing for {code} ({mrn})"})
                if not loinc:
                    stats["unknown_lab_codes"] += 1
                    log.append({"level": "warning", "control_id": cid,
                                "issue": f"unknown lab code {code} kept as local coding"})
                when = parse_ts(f(14)) or parse_ts(field(seg, "OBR", 7))
                status = f(11) or "F"   # OBX-11 result status: F final, C corrected, P preliminary
                lab = {"mrn": mrn, "visit": visit, "code": code,
                       "display": disp, "value": value, "unit": unit,
                       "flag": f(8), "when": when, "status": status, "loinc": loinc,
                       "control_id": cid}
                if status == "C":
                    # A corrected result replaces the earlier one for the same test
                    for i, old in enumerate(labs):
                        if (old["mrn"], old["code"], old["when"]) == (mrn, code, when):
                            labs[i] = lab
                            stats["corrected_results"] += 1
                            log.append({"level": "info", "control_id": cid,
                                        "issue": f"OBX-11=C corrected {code} for {mrn} "
                                                 f"({old['value']} -> {value}); original replaced"})
                            last_lab = lab
                            break
                    else:
                        labs.append(lab)
                        last_lab = lab
                        log.append({"level": "warning", "control_id": cid,
                                    "issue": f"corrected result {code} for {mrn} has no original; kept"})
                    continue
                labs.append(lab)
                last_lab = lab
        else:
            log.append({"level": "warning", "control_id": cid,
                        "issue": f"unsupported message type {mtype}; ignored"})
    # Stub = lab-only patient whose admission never arrived in the feed
    for mrn, p in patients.items():
        if mrn not in adt_patients:
            p["stub"] = True
            stats["stub_patients"] += 1
            log.append({"level": "warning", "control_id": "",
                        "issue": f"patient {mrn} has lab results but no ADT in feed; stub patient retained"})
    return patients, encounters, labs, conditions, log, stats


def to_fhir(patients, encounters, labs, conditions):
    """Build FHIR R4 resources; returns (bundles_by_mrn, counts, problems)."""
    bundles, problems = {}, []
    counts = {"Patient": 0, "Encounter": 0, "Observation": 0, "Condition": 0}
    enc_by_mrn = {}
    for e in encounters.values():
        enc_by_mrn.setdefault(e["mrn"], []).append(e)
    lab_by_mrn, cond_by_mrn = {}, {}
    for l in labs:
        lab_by_mrn.setdefault(l["mrn"], []).append(l)
    for c in conditions:
        cond_by_mrn.setdefault(c["mrn"], []).append(c)

    for mrn, p in patients.items():
        entries = []
        patient = {"resourceType": "Patient", "id": f"pat-{mrn}",
                   "identifier": [{"system": "http://hospital.example/mrn", "value": mrn}],
                   "gender": p["gender"]}
        if p["family"]:
            patient["name"] = [{"family": p["family"], "given": [p["given"]] if p["given"] else []}]
        if p["birth_date"]:
            patient["birthDate"] = p["birth_date"]
        entries.append({"resource": patient})
        counts["Patient"] += 1
        for e in enc_by_mrn.get(mrn, []):
            enc = {"resourceType": "Encounter", "id": f"enc-{e['visit']}",
                   "status": "finished" if e["discharge"] else "in-progress",
                   "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
                             "code": patient_class(e)[0], "display": patient_class(e)[1]},
                   "subject": {"reference": f"Patient/pat-{mrn}"},
                   "period": drop_none({"start": iso(e["admit"]),
                                        "end": iso(e["discharge"])})}
            hosp = {}
            if e.get("admit_source") in ADMIT_SOURCE_FHIR:
                hosp["admitSource"] = {
                    "coding": [{"system": "http://terminology.hl7.org/CodeSystem/admit-source",
                                "code": ADMIT_SOURCE_FHIR[e["admit_source"]]}],
                    "text": f"UB-04 point of origin {e['admit_source']}"}
            if e.get("discharge_disposition") in DISCHARGE_FHIR:
                hosp["dischargeDisposition"] = {
                    "coding": [{"system": "http://terminology.hl7.org/CodeSystem/discharge-disposition",
                                "code": DISCHARGE_FHIR[e["discharge_disposition"]]}],
                    "text": f"UB-04 patient status {e['discharge_disposition']}"}
            if hosp:
                enc["hospitalization"] = hosp
            entries.append({"resource": enc})
            counts["Encounter"] += 1
        for j, l in enumerate(lab_by_mrn.get(mrn, []), 1):
            system = LOINC_SYSTEM if l.get("loinc", l["code"] in KNOWN_LOINC) else LOCAL_SYSTEM
            obs = {"resourceType": "Observation", "id": f"obs-{mrn}-{j}",
                   "status": {"C": "corrected", "P": "preliminary"}.get(l.get("status"), "final"),
                   "code": {"coding": [drop_none({
                                "system": system, "code": l["code"],
                                # display must be the code system's own name;
                                # the sender's OBX-3 text goes in code.text
                                "display": LOINC_DISPLAY.get(l["code"])
                                           if system == LOINC_SYSTEM else l["display"]})],
                            "text": l["display"]},
                   "subject": {"reference": f"Patient/pat-{mrn}"},
                   "performer": [{"reference": f"Organization/{LAB_ORG['id']}"}],
                   **drop_none({"effectiveDateTime": iso(l["when"])}),
                   "valueQuantity": ({"value": l["value"], "unit": l["unit"],
                                      "system": "http://unitsofmeasure.org",
                                      "code": UCUM_CODE.get(l["unit"], l["unit"])} if l["unit"]
                                     else {"value": l["value"]})}
            if l["visit"]:
                obs["encounter"] = {"reference": f"Encounter/enc-{l['visit']}"}
            if l.get("notes"):
                obs["note"] = [{"text": n} for n in l["notes"]]
            entries.append({"resource": obs})
            counts["Observation"] += 1
        for j, c in enumerate(cond_by_mrn.get(mrn, []), 1):
            cond = {"resourceType": "Condition", "id": f"cond-{mrn}-{j}",
                    "clinicalStatus": {"coding": [{
                        "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                        "code": "active"}]},
                    # no coding.display: the sender's DG1-3 text is not the
                    # official ICD-10-CM title, so it goes in code.text
                    "code": {"coding": [{"system": SNOMED_SYSTEM if c.get("vocabulary") == "SNOMED"
                                         else ICD10_SYSTEM, "code": c["code"]}],
                             "text": c["display"]},
                    "subject": {"reference": f"Patient/pat-{mrn}"},
                    **drop_none({"recordedDate": iso(c["recorded"])})}
            if c["visit"]:
                cond["encounter"] = {"reference": f"Encounter/enc-{c['visit']}"}
            entries.append({"resource": cond})
            counts["Condition"] += 1
        if any(e["resource"]["resourceType"] == "Observation" for e in entries):
            entries.append({"resource": dict(LAB_ORG)})
        for e in entries:
            r = e["resource"]
            e["fullUrl"] = f"{FHIR_BASE}/{r['resourceType']}/{r['id']}"
            r["text"] = narrative(r)
        bundles[mrn] = {"resourceType": "Bundle", "type": "collection",
                        "entry": [{"fullUrl": e["fullUrl"], "resource": e["resource"]}
                                  for e in entries]}

    # Structural validation: required fields + resolvable references
    for bundle in bundles.values():
        ids = {e["resource"]["id"] for e in bundle["entry"]}
        for e in bundle["entry"]:
            r = e["resource"]
            if r["resourceType"] == "Observation" and "code" not in r:
                problems.append(f"{r['id']}: Observation without code")
            for key in ("subject", "encounter"):
                ref = r.get(key, {}).get("reference", "")
                if ref and ref.split("/")[-1] not in ids:
                    problems.append(f"{r['id']}: unresolved {key} reference {ref}")
            if r["resourceType"] == "Encounter" and not r["period"].get("start"):
                problems.append(f"{r['id']}: Encounter without period.start")
    return bundles, counts, problems


def write_samples(bundles, out_dir, n=5):
    """Write the first n bundles (all of them when n is None)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for mrn in sorted(bundles)[:n]:
        (out / f"bundle_{mrn}.json").write_text(json.dumps(bundles[mrn], indent=1))
