"""De-identify the OMOP tables before they leave the clinical side.

Applied with ``python run_pipeline.py --deidentify`` and a secret key in
``OMOP_DEID_KEY``. What changes:

- **Identifiers.** ``person_source_value`` (the MRN) and ``visit_source_value``
  (the visit number) become a keyed HMAC-SHA256 pseudonym (first 128 bits, hex),
  so the same patient links across loads without the MRN in the research copy.
  ``person_id`` and the other row ids are already sequential, not derived from
  identifiers.
- **Dates.** Every date and datetime of one person moves by the same number of
  days (1 to 365, earlier), derived from the key and the MRN. Intervals inside a
  patient's record (length of stay, time between labs) are kept exactly.
- **Birth.** Only the shifted year of birth is kept; month, day and birth
  datetime are removed. A person older than 89 at extraction is given the year
  that makes them 90, so all ages above 89 fall into one group.
- **Exclusion list.** The MRNs of persons left out of the load are replaced by
  their pseudonyms.

HIPAA note: removing the MRN, keeping year of birth only and grouping ages
above 89 match those Safe Harbor elements (45 CFR 164.514(b)(2)). Shifted dates
are not Safe Harbor, which allows no date element but the year, and a keyed
hash of the MRN is a pseudonym derived from an identifier, which Safe Harbor's
re-identification code rule does not allow. The result is a pseudonymised
research data set of the kind used under expert determination or a data use
agreement; for strict Safe Harbor, drop the source values and keep years only.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from datetime import date, datetime, timedelta
from typing import Any

MAX_SHIFT_DAYS = 365
AGE_CAP = 90  # ages above 89 are reported as 90

# Date and datetime columns per table that belong to one person.
DATE_COLUMNS = {
    "visit_occurrence": ["visit_start_date", "visit_start_datetime", "visit_end_date", "visit_end_datetime"],
    "measurement": ["measurement_date", "measurement_datetime"],
    "condition_occurrence": ["condition_start_date", "condition_start_datetime",
                             "condition_end_date", "condition_end_datetime"],
    "observation_period": ["observation_period_start_date", "observation_period_end_date"],
}


def key_from_env(var: str = "OMOP_DEID_KEY") -> bytes:
    key = os.environ.get(var, "")
    if len(key) < 32:
        raise SystemExit(f"{var} must hold a secret of at least 32 characters")
    return key.encode()


def pseudonym(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:32]


def shift_days(key: bytes, mrn: str) -> int:
    digest = hmac.new(key, b"date-shift:" + mrn.encode(), hashlib.sha256).digest()
    return -(int.from_bytes(digest[:4], "big") % MAX_SHIFT_DAYS + 1)


def _shift(value: Any, days: int) -> Any:
    if not value:
        return value
    if "T" in value:
        return (datetime.fromisoformat(value) + timedelta(days=days)).isoformat()
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def deidentify(tables: dict[str, list[dict[str, Any]]], key: bytes, extraction_date: str | None,
               excluded: dict[str, Any] | None = None) -> dict[str, Any]:
    """Change the tables in place; return a summary of what was done."""
    shifts: dict[int, int] = {}
    capped = 0
    extracted = date.fromisoformat(extraction_date) if extraction_date else None
    for p in tables["person"]:
        mrn = p["person_source_value"]
        days = shift_days(key, mrn)
        shifts[p["person_id"]] = days
        born = date(p["year_of_birth"], p.get("month_of_birth") or 1, p.get("day_of_birth") or 1)
        p["year_of_birth"] = (born + timedelta(days=days)).year
        if extracted:
            age = extracted.year - born.year - ((extracted.month, extracted.day) < (born.month, born.day))
            if age > AGE_CAP - 1:
                p["year_of_birth"] = extracted.year - AGE_CAP
                capped += 1
        p["month_of_birth"] = p["day_of_birth"] = p["birth_datetime"] = None
        p["person_source_value"] = pseudonym(key, mrn)

    for table, columns in DATE_COLUMNS.items():
        for row in tables.get(table, []):
            days = shifts[row["person_id"]]
            for col in columns:
                row[col] = _shift(row.get(col), days)

    for v in tables.get("visit_occurrence", []):
        if v.get("visit_source_value"):
            v["visit_source_value"] = pseudonym(key, v["visit_source_value"])

    if excluded is not None and excluded.get("persons"):
        excluded["persons"] = sorted(pseudonym(key, m) for m in excluded["persons"])
        excluded["extraction_date"] = None

    return {
        "persons": len(shifts),
        "date_shift_days": {"min": min(shifts.values(), default=0), "max": max(shifts.values(), default=0)},
        "ages_capped_at_90": capped,
        "source_values": "HMAC-SHA256 pseudonyms",
    }
