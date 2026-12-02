"""Minimal, transparent HL7 v2 parser (MSH, EVN, PID, PV1, DG1, OBR, OBX).

Manual parsing is deliberate: every field access is explicit and auditable,
which is what an interface-engine review needs.
"""
from datetime import datetime


def parse_ts(value):
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y%m%d"):
        try:
            return datetime.strptime(value[:len(datetime.now().strftime(fmt))], fmt)
        except ValueError:
            continue
    return None


def split_feed(text):
    """Split a feed into message texts (each starting with MSH)."""
    text = text.replace("\n", "\r")
    parts = [p.strip("\r") for p in text.split("MSH") if p.strip("\r")]
    return ["MSH" + p for p in parts]


def parse_message(text):
    """Parse one HL7 message into {segment_name: [field lists]}.

    Field lists are 1-based via index: fields[n] is HL7 field n
    (index 0 holds the segment name; for MSH, fields[1] is '|').
    """
    segments = {}
    for raw in text.replace("\n", "\r").split("\r"):
        raw = raw.strip()
        if not raw:
            continue
        name = raw[:3]
        if name == "MSH":
            fields = ["MSH", "|"] + raw[4:].split("|")
        else:
            fields = raw.split("|")
        segments.setdefault(name, []).append(fields)
    return segments


def field(segments, name, number, occurrence=0):
    try:
        return segments[name][occurrence][number].strip()
    except (KeyError, IndexError, AttributeError):
        return ""


def component(value, index=0):
    parts = (value or "").split("^")
    return parts[index].strip() if index < len(parts) else ""


def message_type(segments):
    return field(segments, "MSH", 9)


def control_id(segments):
    return field(segments, "MSH", 10)
