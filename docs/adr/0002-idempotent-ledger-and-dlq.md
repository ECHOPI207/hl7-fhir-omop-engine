# ADR-0002: Idempotent ingestion ledger keyed by MSH-10 and SHA-256, with a DLQ

**Status:** accepted · 2026-12-20

## Context
Interfaces resend messages (network retries, replays after an outage). A pipeline that loads a resend twice double-counts lab results. Rejected messages must not be lost either.

## Decision
`ingest.py` records every message by MSH-10 and the SHA-256 of its normalised text. The same message again is acknowledged and stored once; a re-used MSH-10 with different content goes to the dead-letter queue, as does anything the receiver answers AE or AR, with the raw text and reason. `replay-dlq` re-runs parked messages after a fix. The MLLP receiver can route through the ledger (`--db`).

## Consequences
- Ingesting the 773-message feed twice leaves exactly 763 accepted messages and 2 dead letters.
- Control-ID reuse is surfaced as an interface error instead of being silently overwritten.
