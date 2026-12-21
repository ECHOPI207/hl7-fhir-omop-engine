"""Concept lookup for the OMOP load: OHDSI Athena vocabulary, or the curated CSV.

Athena (https://athena.ohdsi.org) gives CONCEPT.csv and CONCEPT_RELATIONSHIP.csv
as tab-separated files after a free download. With them, a source code such as
ICD10CM E11 is found as its own (non-standard) concept, and its standard
concept(s) are followed through the "Maps to" relationship, which can give more
than one target. Without them, mapping/concept_map.csv is used and source
concept ids stay 0.

    python run_pipeline.py --vocab /path/to/athena_download
"""
import csv
import sys
from datetime import date
from pathlib import Path


class CsvConceptMap:
    """The hand-curated mapping/concept_map.csv (standard concepts only)."""
    name = "mapping/concept_map.csv (curated subset)"

    def __init__(self, rows):
        self.rows = rows

    def standard(self, vocabulary, code):
        row = self.rows.get((vocabulary, code))
        return [int(row["omop_concept_id"])] if row else [0]

    def source(self, vocabulary, code):
        return 0

    def named(self, vocabulary, names):
        return 0


def _read(path):
    csv.field_size_limit(sys.maxsize)
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)


class AthenaVocabulary:
    """Athena CONCEPT + CONCEPT_RELATIONSHIP, followed through 'Maps to'."""

    # The engine's vocabulary labels -> Athena vocabulary_id
    VOCABULARY_IDS = {"LOINC": "LOINC", "ICD10CM": "ICD10CM", "UCUM": "UCUM", "SNOMED": "SNOMED",
                      "UB04_ORIGIN": "UB04 Point of Origin",
                      "UB04_DISCHARGE": "UB04 Pt dis status",
                      "CONDITION_STATUS": "Condition Status"}

    def __init__(self, folder, today=None):
        folder = Path(folder)
        self.name = f"OHDSI Athena vocabulary ({folder.name})"
        today = (today or date.today()).strftime("%Y%m%d")
        wanted = set(self.VOCABULARY_IDS.values())
        self.by_code, self.standard_ids, self.by_name = {}, set(), {}
        for r in _read(folder / "CONCEPT.csv"):
            if r["vocabulary_id"] not in wanted or r.get("invalid_reason"):
                continue
            cid = int(r["concept_id"])
            self.by_code[(r["vocabulary_id"], r["concept_code"])] = cid
            self.by_name[(r["vocabulary_id"], r["concept_name"].lower())] = cid
            if r.get("standard_concept") == "S":
                self.standard_ids.add(cid)
        sources = set(self.by_code.values())
        self.maps_to = {}
        for r in _read(folder / "CONCEPT_RELATIONSHIP.csv"):
            if r["relationship_id"] != "Maps to" or r.get("invalid_reason"):
                continue
            if r.get("valid_end_date") and r["valid_end_date"] < today:
                continue
            c1 = int(r["concept_id_1"])
            if c1 in sources:
                self.maps_to.setdefault(c1, []).append(int(r["concept_id_2"]))

    def source(self, vocabulary, code):
        return self.by_code.get((self.VOCABULARY_IDS[vocabulary], code), 0)

    def named(self, vocabulary, names):
        """First standard concept of the vocabulary whose name is one of names."""
        vid = self.VOCABULARY_IDS[vocabulary]
        for name in names:
            cid = self.by_name.get((vid, name.lower()))
            if cid and cid in self.standard_ids:
                return cid
        return 0

    def standard(self, vocabulary, code):
        cid = self.source(vocabulary, code)
        if not cid:
            return [0]
        targets = sorted(set(self.maps_to.get(cid, [])))
        if targets:
            return targets
        return [cid] if cid in self.standard_ids else [0]
