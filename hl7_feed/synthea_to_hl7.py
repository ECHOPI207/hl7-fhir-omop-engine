"""Turn a Synthea CSV export into an HL7 v2.5.1 feed for the engine.

Synthea (https://github.com/synthetichealth/synthea, Apache 2.0) simulates
patients' lives from published clinical and demographic statistics. Its records
are independent of this repo's own feed generator, so running the engine on
them tests the parser, FHIR and OMOP stages on data they were not built around.

For each inpatient and emergency encounter:
- ADT^A01 at its start: PID (MRN from the Synthea patient id, name, birth date,
  sex), PV1 (class I or E, visit number, start time), and DG1 rows: the
  encounter's reason (type A) and conditions diagnosed during it (type F),
  coded in SNOMED CT (SCT).
- ORU^R01 per result time: numeric laboratory results (LOINC) with their UCUM units.
- ADT^A03 at its end.

Messages are written in time order. Nothing else is added: no duplicates, no
malformed messages, no injected edge cases.

    python hl7_feed/synthea_to_hl7.py /path/to/synthea/output/csv hl7_feed/synthea
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

CLASSES = {"inpatient": "I", "emergency": "E"}


def ts(value: str) -> str:
    """Synthea ISO time (2019-04-02T10:11:12Z) or date -> HL7 DTM in UTC."""
    if "T" in value:
        moment = datetime.strptime(value.replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
        return moment.strftime("%Y%m%d%H%M%S") + "+0000"
    return value.replace("-", "")


def esc(text: str) -> str:
    """HL7 escape sequences for the default encoding characters."""
    return (text.replace("\\", "\\E\\").replace("|", "\\F\\").replace("^", "\\S\\")
            .replace("&", "\\T\\").replace("~", "\\R\\"))


def seg(name: str, fields: dict[int, str]) -> str:
    n = max(fields)
    return "|".join([name] + [fields.get(i, "") for i in range(1, n + 1)])


def read(folder: Path, name: str) -> list[dict[str, str]]:
    with open(folder / f"{name}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def convert(csv_dir: Path) -> tuple[str, dict[str, int]]:
    patients = {p["Id"]: p for p in read(csv_dir, "patients")}
    encounters = [e for e in read(csv_dir, "encounters") if e["ENCOUNTERCLASS"] in CLASSES]
    wanted = {e["Id"] for e in encounters}
    conditions: dict[str, list[dict[str, str]]] = defaultdict(list)
    for c in read(csv_dir, "conditions"):
        if c["ENCOUNTER"] in wanted:
            conditions[c["ENCOUNTER"]].append(c)
    results: dict[str, dict[str, list[dict[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for o in read(csv_dir, "observations"):
        if o["ENCOUNTER"] in wanted and o["TYPE"] == "numeric" and o["CATEGORY"] == "laboratory":
            results[o["ENCOUNTER"]][o["DATE"]].append(o)

    events: list[tuple[str, int, str]] = []   # (time, order, message body without MSH)
    counts = {"patients": 0, "encounters": len(encounters), "results": 0, "diagnoses": 0}
    seen_patients = set()
    for e in encounters:
        p = patients[e["PATIENT"]]
        seen_patients.add(p["Id"])
        mrn = "SYN" + p["Id"].replace("-", "").upper()
        visit = "SV" + e["Id"].replace("-", "").upper()
        pid = seg("PID", {1: "1", 3: f"{mrn}^^^SYNTHEA^MR",
                          5: f"{esc(p['LAST'])}^{esc(p['FIRST'])}",
                          7: ts(p["BIRTHDATE"]), 8: p["GENDER"]})
        pclass = CLASSES[e["ENCOUNTERCLASS"]]
        dg1: list[str] = []
        if e["REASONCODE"]:
            dg1.append(seg("DG1", {1: str(len(dg1) + 1),
                                   3: f"{e['REASONCODE']}^{esc(e['REASONDESCRIPTION'])}^SCT", 6: "A"}))
        coded = {e["REASONCODE"]}
        for c in conditions[e["Id"]]:
            if c["CODE"] in coded:
                continue
            coded.add(c["CODE"])
            dg1.append(seg("DG1", {1: str(len(dg1) + 1),
                                   3: f"{c['CODE']}^{esc(c['DESCRIPTION'])}^SCT", 6: "F"}))
        counts["diagnoses"] += len(dg1)
        events.append((e["START"], 0, "\r".join(
            ["ADT^A01", seg("EVN", {1: "A01", 2: ts(e["START"])}), pid,
             seg("PV1", {1: "1", 2: pclass, 19: visit, 44: ts(e["START"])}), *dg1])))
        for when, obs in sorted(results[e["Id"]].items()):
            lines = ["ORU^R01", pid, seg("PV1", {1: "1", 2: pclass, 19: visit}),
                     seg("OBR", {1: "1", 3: f"{visit}-{ts(when)}", 4: "LAB^Laboratory results^L",
                                 7: ts(when)})]
            for k, o in enumerate(obs, 1):
                lines.append(seg("OBX", {1: str(k), 2: "NM",
                                         3: f"{o['CODE']}^{esc(o['DESCRIPTION'])}^LN",
                                         5: o["VALUE"], 6: esc(o["UNITS"]), 11: "F", 14: ts(when)}))
            counts["results"] += len(obs)
            events.append((when, 1, "\r".join(lines)))
        if e["STOP"]:
            events.append((e["STOP"], 2, "\r".join(
                ["ADT^A03", seg("EVN", {1: "A03", 2: ts(e["STOP"])}), pid,
                 seg("PV1", {1: "1", 2: pclass, 19: visit, 44: ts(e["START"]), 45: ts(e["STOP"])})])))
    counts["patients"] = len(seen_patients)

    messages = []
    for n, (when, _order, body) in enumerate(sorted(events, key=lambda x: (x[0], x[1])), 1):
        mtype, rest = body.split("\r", 1)
        msh = f"MSH|^~\\&|SYNTHEA|SYNHOSP|ENGINE|HOSP|{ts(when)}||{mtype}|SYN{n:07d}|P|2.5.1"
        messages.append(msh + "\r" + rest)
    counts["messages"] = len(messages)
    return "\r".join(messages) + "\r", counts


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print(__doc__)
        return 2
    csv_dir, out = Path(args[0]), Path(args[1])
    feed, counts = convert(csv_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "feed.hl7").write_text(feed, encoding="utf-8")
    manifest = {"source": "Synthea CSV export", **counts}
    (out / "feed_manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
