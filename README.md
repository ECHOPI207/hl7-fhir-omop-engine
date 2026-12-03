# HL7 → FHIR → OMOP Interoperability Engine

[![CI](https://github.com/ECHOPI207/hl7-fhir-omop-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/ECHOPI207/hl7-fhir-omop-engine/actions/workflows/ci.yml)

773 HL7 messages in; exact reconciliation out: 203 persons, 200 visits, 926 measurements.

## What it does
Parses an HL7 v2 feed (ADT/ORU), deduplicates and quarantines malformed messages, maps to FHIR R4 bundles, then to OMOP CDM tables — with a reconciliation ledger proving every input message is accounted for exactly once.

## Key results (executed)
- 773 messages = 763 processed + 8 duplicates + 2 rejected (with reasons).
- Exact reconciliation: **203 persons / 200 visits / 926 measurements / 200 conditions**.
- Measurement concept coverage 99.24%; 11 data-quality checks pass.

## Reproduce
```bash
pip install -r requirements.txt
python run_pipeline.py    # HL7 -> FHIR -> OMOP + reconciliation
python dq_checks.py       # data-quality suite
python test_project.py
```

## Layout
- `hl7_parser.py`, `to_fhir.py`, `to_omop.py` — the three stages
- `mapping/` — code-system mappings; `hl7_feed/` — input feed; `fhir_bundles/`, `omop/` — outputs

---

**Author:** Mohamed Mostafa Mohamed — Health & Biomedical Informatics
**Portfolio:** https://echopi207.github.io/biomedical-informatics-portfolio/
