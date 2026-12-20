"""Idempotent ingestion ledger and a replayable dead-letter queue (DLQ).

Every message that reaches the engine is recorded once in `ingestion_ledger`,
keyed by MSH-10 and the SHA-256 of its normalised text:
  - the same message again (same MSH-10, same content) is a duplicate: it is
    acknowledged and counted, but stored only once, so replaying a whole feed
    twice gives exactly the same result
  - the same MSH-10 with different content is put in the DLQ, because a
    sender re-using a control ID is an interface error to look at
  - a message the receiver would answer AE or AR goes to the DLQ with its
    raw text and the reason, and `replay-dlq` re-runs it later (for example
    after a mapping or rule fix)

    python ingest.py ingest hl7_feed/feed.hl7 --db ingestion.db
    python ingest.py replay-dlq --db ingestion.db
    python ingest.py export --db ingestion.db --out accepted.hl7
"""
import argparse
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from hl7_parser import control_id, parse_message, split_feed
from mllp import default_handler

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_ledger (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    control_id   TEXT,
    sha256       TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    status       TEXT NOT NULL,      -- accepted | duplicate | dead_letter | replayed
    reason       TEXT
);
CREATE TABLE IF NOT EXISTS accepted_messages (
    control_id   TEXT PRIMARY KEY,
    sha256       TEXT NOT NULL,
    raw          TEXT NOT NULL,
    accepted_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dead_letter_queue (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    control_id   TEXT,
    sha256       TEXT NOT NULL,
    raw          TEXT NOT NULL,
    reason       TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    replayed_at  TEXT
);
"""


def now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise(message):
    return "\r".join(s.strip() for s in message.replace("\r\n", "\r").replace("\n", "\r").split("\r")
                     if s.strip())


def digest(message):
    return hashlib.sha256(normalise(message).encode("utf-8")).hexdigest()


BUSY_TIMEOUT_MS = 5000


class Ledger:
    """SQLite ledger. Each ingest runs in one BEGIN IMMEDIATE transaction, so the
    duplicate check and the write cannot interleave with another process (an MLLP
    receiver and a DLQ replay on the same file). A file database uses WAL, so
    readers never block the writer, and a busy writer is waited for, not failed."""

    def __init__(self, db_path=":memory:", handler=default_handler):
        self.con = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
        self.con.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        if str(db_path) != ":memory:":
            self.con.execute("PRAGMA journal_mode = WAL")
        self.con.executescript(SCHEMA)
        self.handler = handler

    @contextmanager
    def _transaction(self):
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        self.con.execute("COMMIT")

    def close(self):
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _log(self, cid, sha, status, reason=None):
        self.con.execute("INSERT INTO ingestion_ledger (control_id, sha256, received_at, status, reason)"
                         " VALUES (?, ?, ?, ?, ?)", (cid, sha, now(), status, reason))

    def _dead_letter(self, cid, sha, raw, reason):
        self.con.execute("INSERT INTO dead_letter_queue (control_id, sha256, raw, reason, received_at)"
                         " VALUES (?, ?, ?, ?, ?)", (cid, sha, raw, reason, now()))
        self._log(cid, sha, "dead_letter", reason)

    def ingest(self, message):
        """Record one message; returns (ack_code, status)."""
        with self._transaction():
            return self._ingest(message)

    def _ingest(self, message):
        raw = normalise(message)
        sha = digest(raw)
        cid = control_id(parse_message(raw)) if raw.startswith("MSH") else ""
        known = self.con.execute("SELECT sha256 FROM accepted_messages WHERE control_id = ?",
                                 (cid,)).fetchone() if cid else None
        if known and known[0] == sha:
            self._log(cid, sha, "duplicate")
            return "AA", "duplicate"
        parked = self.con.execute("SELECT reason FROM dead_letter_queue WHERE sha256 = ?"
                                  " AND replayed_at IS NULL", (sha,)).fetchone()
        if parked:   # the same bad message again: logged, not queued twice
            self._log(cid, sha, "duplicate", parked[0])
            return "AE", "duplicate"
        if known:
            self._dead_letter(cid, sha, raw, "MSH-10 control ID re-used with different content")
            return "AE", "dead_letter"
        code, text = self.handler(raw)
        if code == "AA":
            self.con.execute("INSERT INTO accepted_messages VALUES (?, ?, ?, ?)", (cid, sha, raw, now()))
            self._log(cid, sha, "accepted")
            status = "accepted"
        else:
            self._dead_letter(cid, sha, raw, text or code)
            status = "dead_letter"
        return code, status

    def ingest_feed(self, feed_text):
        return [self.ingest(m) for m in split_feed(feed_text)]

    def replay_dlq(self, handler=None):
        """Re-run every pending DLQ message; returns how many were accepted now."""
        if handler:
            self.handler = handler
        with self._transaction():
            return self._replay()

    def _replay(self):
        rows = self.con.execute("SELECT id, control_id, sha256, raw FROM dead_letter_queue"
                                " WHERE replayed_at IS NULL ORDER BY id").fetchall()
        accepted = 0
        for row_id, cid, sha, raw in rows:
            known = self.con.execute("SELECT 1 FROM accepted_messages WHERE control_id = ?",
                                     (cid,)).fetchone() if cid else None
            code, _ = self.handler(raw)
            if code == "AA" and cid and not known:
                self.con.execute("INSERT INTO accepted_messages VALUES (?, ?, ?, ?)", (cid, sha, raw, now()))
                self.con.execute("UPDATE dead_letter_queue SET replayed_at = ? WHERE id = ?", (now(), row_id))
                self._log(cid, sha, "replayed")
                accepted += 1
        return accepted

    def accepted_feed(self):
        rows = self.con.execute("SELECT raw FROM accepted_messages ORDER BY rowid").fetchall()
        return "\r".join(r[0] for r in rows)

    def counts(self):
        q = lambda sql: self.con.execute(sql).fetchone()[0]
        return {
            "ledger_rows": q("SELECT COUNT(*) FROM ingestion_ledger"),
            "accepted": q("SELECT COUNT(*) FROM accepted_messages"),
            "duplicates": q("SELECT COUNT(*) FROM ingestion_ledger WHERE status = 'duplicate'"),
            "dead_letter_pending": q("SELECT COUNT(*) FROM dead_letter_queue WHERE replayed_at IS NULL"),
            "dead_letter_replayed": q("SELECT COUNT(*) FROM dead_letter_queue WHERE replayed_at IS NOT NULL"),
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("ingest")
    i.add_argument("feed")
    for p in (i, sub.add_parser("replay-dlq"), sub.add_parser("export")):
        p.add_argument("--db", default="ingestion.db")
    sub.choices["export"].add_argument("--out", default="accepted.hl7")
    args = ap.parse_args()
    ledger = Ledger(args.db)
    if args.cmd == "ingest":
        ledger.ingest_feed(Path(args.feed).read_text())
    elif args.cmd == "replay-dlq":
        print("replayed into accepted:", ledger.replay_dlq())
    elif args.cmd == "export":
        Path(args.out).write_text(ledger.accepted_feed())
    print(json.dumps(ledger.counts(), indent=1))


if __name__ == "__main__":
    main()
