"""Send an HL7 v2 feed to an MLLP receiver and report ACKs, throughput and latency.

    python mllp_sender.py hl7_feed/feed.hl7 --port 2575

To try it end to end on one machine, start `python mllp.py serve` first.
"""
import argparse
import asyncio
import json
import statistics
import time
from collections import Counter
from pathlib import Path

from hl7_parser import field, parse_message, split_feed
from mllp import send


def percentile(values, pct):
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1))))
    return ordered[k]


def run(feed_path, host, port):
    messages = split_feed(Path(feed_path).read_text())
    t0 = time.perf_counter()
    results = asyncio.run(send(messages, host, port))
    elapsed = time.perf_counter() - t0
    codes = Counter(field(parse_message(ack), "MSA", 1) for ack, _ in results)
    latencies_ms = [s * 1000 for _, s in results]
    return {
        "messages_sent": len(messages),
        "acks": dict(codes),
        "throughput_msg_per_s": round(len(messages) / elapsed, 1) if elapsed else None,
        "latency_ms_p50": round(statistics.median(latencies_ms), 2),
        "latency_ms_p95": round(percentile(latencies_ms, 95), 2),
        "latency_ms_p99": round(percentile(latencies_ms, 99), 2),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("feed")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2575)
    args = ap.parse_args()
    print(json.dumps(run(args.feed, args.host, args.port), indent=1))


if __name__ == "__main__":
    main()
