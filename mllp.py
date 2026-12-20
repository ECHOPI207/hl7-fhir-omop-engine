"""MLLP transport for HL7 v2: a receiver that answers every message with an ACK.

Framing (HL7 MLLP release 2): <VT> message <FS><CR>, i.e. 0x0B ... 0x1C 0x0D.
Each received message is answered with an HL7 ACK:
  AA  application accept  - parsed and accepted
  AE  application error   - parsed, but the engine rejected it (e.g. no PID)
  AR  application reject  - not a usable HL7 message (no MSH or no MSH-10)

Run a receiver:   python mllp.py serve --port 2575 --inbox inbox.hl7
  or, recording every message in the ingestion ledger and DLQ:
                  python mllp.py serve --port 2575 --db ingestion.db
Send a feed:      python mllp_sender.py hl7_feed/feed.hl7 --port 2575
"""
import argparse
import asyncio
from datetime import datetime, timezone

from hl7_parser import component, control_id, field, message_type, parse_message

START, END = b"\x0b", b"\x1c\x0d"


def frame(message: str) -> bytes:
    return START + message.encode("utf-8") + END


def unframe(buffer: bytes):
    """Split complete MLLP frames off a byte buffer; returns (messages, rest)."""
    messages = []
    while True:
        start = buffer.find(START)
        end = buffer.find(END, start + 1)
        if start == -1 or end == -1:
            return messages, buffer
        messages.append(buffer[start + 1:end].decode("utf-8", errors="replace"))
        buffer = buffer[end + len(END):]


def build_ack(message: str, code: str, text: str = "") -> str:
    """HL7 v2.5.1 ACK for a received message (MSH + MSA, plus ERR on AE/AR)."""
    seg = parse_message(message) if message.lstrip().startswith("MSH") else {}
    now = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    cid = control_id(seg) if seg else ""
    trigger = component(message_type(seg), 1) if seg else ""
    msh = "|".join([
        "MSH", "^~\\&", "ENGINE", "HOSP",
        field(seg, "MSH", 3) if seg else "", field(seg, "MSH", 4) if seg else "",
        now, "", f"ACK^{trigger}^ACK" if trigger else "ACK",
        f"ACK{cid or now}", "P", "2.5.1"])
    lines = [msh, "|".join(["MSA", code, cid] + ([text] if text else []))]
    if code != "AA":
        severity = "E"
        lines.append("|".join(["ERR", "", "", "", severity, "", "", "", text]))
    return "\r".join(lines)


def default_handler(message: str):
    """Decide AA / AE / AR for one message without side effects."""
    if not message.lstrip().startswith("MSH"):
        return "AR", "no MSH segment"
    seg = parse_message(message)
    if not control_id(seg):
        return "AR", "MSH-10 message control ID missing"
    if "PID" not in seg:
        return "AE", "PID segment missing"
    if not component(field(seg, "PID", 3), 0):
        return "AE", "PID-3 patient identifier missing"
    return "AA", ""


class MLLPServer:
    """asyncio MLLP receiver. handler(message) -> (ack_code, text)."""

    def __init__(self, handler=default_handler, inbox=None):
        self.handler = handler
        self.inbox = inbox
        self.received = 0

    async def _client(self, reader, writer):
        buffer = b""
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                messages, buffer = unframe(buffer + chunk)
                for message in messages:
                    self.received += 1
                    try:
                        code, text = self.handler(message)
                    except Exception as exc:  # never drop a message without an answer
                        code, text = "AE", f"engine error: {exc}"
                    if code == "AA" and self.inbox:
                        with open(self.inbox, "a", encoding="utf-8") as fh:
                            fh.write(message.replace("\n", "\r").rstrip("\r") + "\r")
                    writer.write(frame(build_ack(message, code, text)))
                    await writer.drain()
        finally:
            writer.close()

    async def start(self, host="127.0.0.1", port=2575):
        self.server = await asyncio.start_server(self._client, host, port)
        return self.server.sockets[0].getsockname()[1]

    async def serve_forever(self, host="127.0.0.1", port=2575):
        actual = await self.start(host, port)
        print(f"MLLP receiver listening on {host}:{actual}")
        async with self.server:
            await self.server.serve_forever()


async def send(messages, host="127.0.0.1", port=2575):
    """Send messages one at a time and wait for each ACK; returns [(ack, seconds)]."""
    import time
    reader, writer = await asyncio.open_connection(host, port)
    results, buffer = [], b""
    try:
        for message in messages:
            t0 = time.perf_counter()
            writer.write(frame(message))
            await writer.drain()
            acks = []
            while not acks:
                chunk = await reader.read(65536)
                if not chunk:
                    raise ConnectionError("receiver closed the connection")
                acks, buffer = unframe(buffer + chunk)
            results.append((acks[0], time.perf_counter() - t0))
    finally:
        writer.close()
        await writer.wait_closed()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=2575)
    s.add_argument("--inbox", default="inbox.hl7", help="accepted messages are appended here")
    s.add_argument("--db", help="record every message in this ingestion ledger (see ingest.py)")
    args = ap.parse_args()
    handler = default_handler
    if args.db:
        from ingest import Ledger
        handler = Ledger(args.db).ingest   # idempotent: duplicates are ACKed, stored once
    asyncio.run(MLLPServer(handler=handler, inbox=None if args.db else args.inbox)
                .serve_forever(args.host, args.port))


if __name__ == "__main__":
    main()
