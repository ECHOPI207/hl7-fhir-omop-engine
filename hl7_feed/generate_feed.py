"""Generate a synthetic HL7 v2 feed simulating an EHR interface engine.

200 synthetic patients, ADT^A01 / ADT^A03 / ORU^R01 messages, seeded for
reproducibility. Deliberate edge cases are injected and counted in the
manifest: duplicate control IDs, out-of-order discharges, missing PID
fields, unknown local lab codes, missing units, malformed messages and
lab results for patients with no admission message.
"""
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
SEED = 42
N_PATIENTS = 200

FIRST_M = ["JOHN", "JAMES", "ROBERT", "MICHAEL", "DAVID", "OMAR", "KARIM", "YUSSEF"]
FIRST_F = ["MARY", "ANNA", "SARAH", "EMMA", "LINA", "NOUR", "HANA", "MAY"]
LAST = ["DOE", "SMITH", "HASSAN", "IBRAHIM", "ALI", "BROWN", "KHAN", "MILLER"]
WARDS = ["CARD", "MED", "SURG", "ICU", "PEDS", "NEUR"]

# PV1-14 admit source and PV1-36 discharge disposition, written with UB-04 codes
# as US senders usually do (HL7 tables 0023 and 0112 are user-defined). Chosen
# from the patient index, not the random stream, so the rest of the feed is
# unchanged. UB-04 point of origin: 1 non-health-care facility (e.g. home),
# 2 clinic or physician office, 4 transfer from a hospital. UB-04 patient
# status: 01 home or self care, 03 skilled nursing facility, 06 home health.
ADMIT_SOURCES = ["1", "1", "2", "4"]
DISCHARGE_DISPOSITIONS = ["01", "01", "06", "03"]

CONDITIONS = [("E11", "Type 2 diabetes mellitus", 0.25),
              ("I10", "Essential hypertension", 0.25),
              ("J18", "Pneumonia", 0.15),
              ("I50", "Heart failure", 0.10),
              ("N18", "Chronic kidney disease", 0.10),
              ("K35", "Acute appendicitis", 0.15)]

LABS = {  # LOINC: (display, unit, normal range, generator key)
    "4548-4": ("Hemoglobin A1c", "%", "4.0-5.6"),
    "2345-7": ("Glucose", "mg/dL", "70-99"),
    "2160-0": ("Creatinine", "mg/dL", "0.6-1.3"),
    "2951-2": ("Sodium", "mmol/L", "136-145"),
    "2823-3": ("Potassium", "mmol/L", "3.5-5.1"),
    "718-7": ("Hemoglobin", "g/dL", "12.0-16.0"),
    "6690-2": ("Leukocytes", "10^9/L", "4.0-11.0"),
    "2093-3": ("Cholesterol total", "mg/dL", "100-199"),
}


def ts(dt):
    return dt.strftime("%Y%m%d%H%M%S")


def seg(name, fields):
    """Build a segment from a {field_number: value} dict (1-based)."""
    if name == "MSH":
        out = ["MSH", "^~\\&"]
        for i in range(3, max(fields) + 1):
            out.append(str(fields.get(i, "")))
        return "|".join(out)
    out = [name]
    for i in range(1, max(fields) + 1):
        out.append(str(fields.get(i, "")))
    return "|".join(out)


def lab_value(rng, code, cond):
    if code == "4548-4":
        return round(rng.uniform(7.0, 11.5) if cond == "E11" else rng.uniform(4.8, 6.2), 1)
    if code == "2345-7":
        return int(rng.uniform(140, 320) if cond == "E11" else rng.uniform(75, 130))
    if code == "2160-0":
        return round(rng.uniform(1.4, 3.2) if cond == "N18" else rng.uniform(0.6, 1.3), 2)
    if code == "2951-2":
        return int(rng.uniform(132, 148))
    if code == "2823-3":
        return round(rng.uniform(3.4, 5.6), 1)
    if code == "718-7":
        return round(rng.uniform(9.5, 16.5), 1)
    if code == "6690-2":
        return round(rng.uniform(9, 18) if cond == "J18" else rng.uniform(4, 11), 1)
    if code == "2093-3":
        return int(rng.uniform(150, 280))
    return 0


def main():
    rng = random.Random(SEED)
    messages = []
    counter = [0]

    def next_id():
        counter[0] += 1
        return f"MSG{counter[0]:06d}"

    def msh(msg_type, when, cid=None):
        return seg("MSH", {3: "EHR", 4: "HOSP", 5: "ENGINE", 6: "HOSP",
                           7: ts(when), 9: msg_type, 10: cid or next_id(),
                           11: "P", 12: "2.5.1"})

    def pid(mrn, name, dob, gender):
        return seg("PID", {1: 1, 3: f"{mrn}^^^HOSP^MR", 5: name,
                           7: dob or "", 8: gender or ""})

    edge = {"duplicates": 0, "out_of_order_discharge": 0, "missing_dob": 0,
            "missing_gender": 0, "unknown_lab_code": 0, "missing_units": 0,
            "malformed_no_pid": 0, "unknown_patient_oru": 0}
    base = datetime(2025, 1, 1, 8, 0, 0)
    dup_candidates = []

    for i in range(1, N_PATIENTS + 1):
        mrn = f"MRN{i:06d}"
        gender = rng.choice("MF")
        first = rng.choice(FIRST_M if gender == "M" else FIRST_F)
        name = f"{rng.choice(LAST)}^{first}"
        dob = datetime(rng.randint(1935, 2015), rng.randint(1, 12), rng.randint(1, 28))
        cond_code, cond_name, _ = rng.choices(
            CONDITIONS, weights=[c[2] for c in CONDITIONS])[0]
        admit = base + timedelta(days=rng.randint(0, 170), hours=rng.randint(0, 12))
        los = rng.randint(1, 12)
        discharge = admit + timedelta(days=los, hours=rng.randint(0, 8))
        visit = f"V{i:06d}"
        ward = rng.choice(WARDS)

        dob_s, gen_s = dob.strftime("%Y%m%d"), gender
        if i in (17, 88):
            dob_s = ""
            edge["missing_dob"] += 1
        if i in (43, 150):
            gen_s = ""
            edge["missing_gender"] += 1

        a01 = [msh("ADT^A01", admit),
               seg("EVN", {1: "A01", 2: ts(admit)}),
               pid(mrn, name, dob_s, gen_s),
               seg("PV1", {1: 1, 2: "I", 3: f"{ward}^{rng.randint(100,399)}^{rng.randint(1,4)}",
                           14: ADMIT_SOURCES[i % len(ADMIT_SOURCES)], 19: visit, 44: ts(admit)}),
               seg("DG1", {1: 1, 3: f"{cond_code}^{cond_name}^I10", 6: "A"})]
        messages.append("\r".join(a01))
        if i % 25 == 0:
            dup_candidates.append("\r".join(a01))

        # Lab panels during the stay
        codes = ["2160-0", "2951-2", "2823-3", "718-7", "6690-2", "2093-3"]
        if cond_code == "E11":
            codes += ["4548-4", "2345-7"]
        rng.shuffle(codes)
        chosen = codes[:rng.randint(3, len(codes))]
        panels = [chosen[j:j + 3] for j in range(0, len(chosen), 3)]
        for p, panel in enumerate(panels):
            when = admit + timedelta(days=min(p, los), hours=2)
            lines = [msh("ORU^R01", when),
                     pid(mrn, name, dob_s, gen_s),
                     seg("PV1", {1: 1, 2: "I", 19: visit}),
                     seg("OBR", {1: 1, 3: f"ORD{i:06d}-{p}", 4: "LAB^Laboratory panel^L",
                                 7: ts(when)})]
            for k, code in enumerate(panel, 1):
                disp, unit, ref = LABS[code]
                val = lab_value(rng, code, cond_code)
                flag = "H" if code == "4548-4" and val > 6.5 else "N"
                if i in (5, 61, 120) and k == 1:
                    code, disp = "XYZ-999", "Local assay X"
                    edge["unknown_lab_code"] += 1
                if i in (9, 77) and k == 1:
                    unit = ""
                    edge["missing_units"] += 1
                lines.append(seg("OBX", {1: k, 2: "NM", 3: f"{code}^{disp}^LN",
                                         5: val, 6: unit, 7: ref, 8: flag,
                                         11: "F", 14: ts(when)}))
            messages.append("\r".join(lines))

        dis_when = discharge
        if i in (31, 102, 177):
            dis_when = admit - timedelta(days=1)
            edge["out_of_order_discharge"] += 1
        a03 = [msh("ADT^A03", dis_when),
               seg("EVN", {1: "A03", 2: ts(dis_when)}),
               pid(mrn, name, dob_s, gen_s),
               seg("PV1", {1: 1, 2: "I", 19: visit,
                           36: DISCHARGE_DISPOSITIONS[i % len(DISCHARGE_DISPOSITIONS)],
                           44: ts(admit), 45: ts(dis_when)})]
        messages.append("\r".join(a03))

    # Duplicates: resend 8 earlier A01 messages verbatim (same control ID)
    for dup in dup_candidates[:8]:
        messages.append(dup)
        edge["duplicates"] += 1
    # Malformed: two messages without PID
    for j in range(2):
        when = base + timedelta(days=180 + j)
        messages.append("\r".join([msh("ADT^A01", when),
                                   seg("EVN", {1: "A01", 2: ts(when)})]))
        edge["malformed_no_pid"] += 1
    # ORU for patients with no admission message
    for j in range(3):
        mrn = f"MRN90000{j + 1}"
        when = base + timedelta(days=190 + j, hours=3)
        messages.append("\r".join([
            msh("ORU^R01", when),
            pid(mrn, f"UNKNOWN^CASE{j + 1}", "19900101", "F"),
            seg("OBR", {1: 1, 3: f"ORD90000{j}", 4: "LAB^Laboratory panel^L", 7: ts(when)}),
            seg("OBX", {1: 1, 2: "NM", 3: "2345-7^Glucose^LN", 5: 210,
                        6: "mg/dL", 7: "70-99", 8: "H", 11: "F", 14: ts(when)})]))
        edge["unknown_patient_oru"] += 1

    rng.shuffle(messages)
    feed = "\r".join(messages) + "\r"
    (HERE / "feed.hl7").write_text(feed)
    samples = [m for m in messages if "ADT^A01" in m][:1] + \
              [m for m in messages if "ORU^R01" in m][:1] + \
              [m for m in messages if "ADT^A03" in m][:1]
    for n, s in enumerate(samples, 1):
        (HERE / f"sample_{n:02d}.hl7").write_text(s.replace("\r", "\n") + "\n")
    manifest = {"seed": SEED, "patients_generated": N_PATIENTS,
                "messages_total": len(messages), "edge_cases": edge,
                "note": "Synthetic feed simulating an EHR interface engine; "
                        "no real patient data."}
    (HERE / "feed_manifest.json").write_text(json.dumps(manifest, indent=1))
    print(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
