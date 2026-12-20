# ADR-0001: A transparent HL7 v2 parser instead of a library

**Status:** accepted · 2026-12-20

## Context
`hl7apy` and `python-hl7` parse HL7 v2 well. This project is also a teaching and review piece, where every field access should be visible, and the engine needs only part of v2.5.1.

## Decision
Keep a small parser (`hl7_parser.py`) that still handles what real feeds send: separators read from MSH-1/MSH-2, escape sequences, repetitions and subcomponents, and message boundaries only at an MSH segment. Message types: ADT A01/A03/A08/A40 and ORU R01 with corrected results and NTE. Each behaviour has a test.

## Consequences
- No dependency, and the mapping from HL7 field to FHIR/OMOP column is readable in one place.
- Not a conformance-validating parser: unknown segments are kept but not checked against the v2.5.1 message structure. A production engine would add that (for example with `hl7apy` validation) at the receiver.
