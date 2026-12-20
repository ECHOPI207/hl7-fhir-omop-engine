"""Minimal, transparent HL7 v2 parser (MSH, EVN, PID, PV1, DG1, OBR, OBX).

Manual parsing is deliberate: every field access is explicit and auditable,
which is what an interface-engine review needs.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# HL7 v2 DTM values may carry a UTC offset (e.g. 20250318170000+0200). When
# they do not, they are read in SOURCE_TZ, the sending system's local time zone
# (set HL7_SOURCE_TZ, e.g. "Africa/Cairo"; the default UTC is a stated
# assumption, not a fact about the feed). Timestamps with a time part are
# normalised to naive UTC; date-only values (e.g. PID-7 birth date) are kept
# as calendar dates and never shifted.
SOURCE_TZ = ZoneInfo(os.environ.get("HL7_SOURCE_TZ", "UTC"))
_DTM = re.compile(r"^(\d{8,14})(?:\.\d+)?([+-]\d{4})?$")


def parse_ts(value):
    if not value:
        return None
    match = _DTM.match(value.strip())
    if not match:
        return None
    digits, offset = match.groups()
    for fmt, size in (("%Y%m%d%H%M%S", 14), ("%Y%m%d%H%M", 12), ("%Y%m%d", 8)):
        if len(digits) >= size:
            try:
                dt = datetime.strptime(digits[:size], fmt)
            except ValueError:
                return None
            break
    else:
        return None
    if size == 8 and not offset:
        return dt  # date only: no time zone conversion
    if offset:
        sign = 1 if offset[0] == "+" else -1
        minutes = sign * (int(offset[1:3]) * 60 + int(offset[3:5]))
        tz = timezone(timedelta(minutes=minutes))
    else:
        tz = SOURCE_TZ
    return dt.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)


def split_feed(text):
    """Split a feed into message texts.

    A message starts at a segment whose name is MSH (the first three characters
    of a segment line), never at the letters "MSH" inside a field value.
    """
    messages, current = [], []
    for segment in text.replace("\r\n", "\r").replace("\n", "\r").split("\r"):
        if not segment.strip():
            continue
        if segment.startswith("MSH") and current:
            messages.append("\r".join(current))
            current = []
        current.append(segment)
    if current:
        messages.append("\r".join(current))
    return messages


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
