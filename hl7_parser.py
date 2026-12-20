"""Transparent HL7 v2 parser (MSH, EVN, PID, PV1, MRG, DG1, OBR, OBX, NTE).

Manual parsing is deliberate: every field access is explicit and auditable,
which is what an interface-engine review needs.
"""
import os
import re
from datetime import UTC, datetime, timedelta, timezone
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
    return dt.replace(tzinfo=tz).astimezone(UTC).replace(tzinfo=None)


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


STANDARD_ENCODING = "^~\\&"   # component, repetition, escape, subcomponent


def encoding_characters(text):
    """Field separator and encoding characters, read from MSH-1 and MSH-2."""
    text = text.lstrip()
    if not text.startswith("MSH") or len(text) < 8:
        return "|", STANDARD_ENCODING
    return text[3], text[4:8]


def parse_message(text):
    """Parse one HL7 v2 message into {segment_name: [field lists]}.

    The field separator and encoding characters come from MSH-1 and MSH-2, so a
    sender that uses e.g. '#' or '$' is read correctly; values are normalised to
    the standard ^ ~ \\ & characters. Field lists are 1-based via index:
    fields[n] is HL7 field n (index 0 holds the segment name; for MSH,
    fields[1] is MSH-1 and fields[2] is MSH-2). Segment order is kept under
    the key "_order" as (name, fields) pairs, for segments such as NTE that
    belong to the segment before them.
    """
    fs, enc = encoding_characters(text)
    translate = str.maketrans(dict(zip(enc, STANDARD_ENCODING, strict=True)))
    segments = {"_order": []}
    for raw in text.replace("\r\n", "\r").replace("\n", "\r").split("\r"):
        raw = raw.strip()
        if not raw:
            continue
        name = raw[:3]
        if name == "MSH":
            fields = ["MSH", fs, STANDARD_ENCODING] + [
                f.translate(translate) for f in raw[4:].split(fs)[1:]]
        else:
            fields = [f.translate(translate) for f in raw.split(fs)]
        segments.setdefault(name, []).append(fields)
        segments["_order"].append((name, fields))
    return segments


_ESCAPES = {"F": "|", "S": "^", "T": "&", "R": "~", "E": "\\", ".br": "\n"}


def unescape(value):
    """Decode HL7 escape sequences (\\F\\ \\S\\ \\T\\ \\R\\ \\E\\ \\.br\\ \\Xhh\\)."""
    if "\\" not in value:
        return value
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\":
            j = value.find("\\", i + 1)
            if j == -1:
                out.append(value[i:])
                break
            code = value[i + 1:j]
            if code in _ESCAPES:
                out.append(_ESCAPES[code])
            elif code.startswith("X") and len(code) > 1:
                try:
                    out.append(bytes.fromhex(code[1:]).decode("latin-1"))
                except ValueError:
                    out.append(value[i:j + 1])
            else:
                out.append(value[i:j + 1])   # unknown escape kept as sent
            i = j + 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def repetitions(segments, name, number, occurrence=0):
    """All repetitions (~) of a field."""
    try:
        raw = segments[name][occurrence][number]
    except (KeyError, IndexError, TypeError):
        return []
    return [r.strip() for r in raw.split("~") if r.strip()]


def field(segments, name, number, occurrence=0):
    """First repetition of a field, still component-encoded (use component())."""
    reps = repetitions(segments, name, number, occurrence)
    return reps[0] if reps else ""


def component(value, index=0, sub=None):
    """One component (^) of a field, escape sequences decoded.

    With sub, one subcomponent (&) of that component.
    """
    parts = (value or "").split("~")[0].split("^")
    if index >= len(parts):
        return ""
    part = parts[index]
    if sub is not None:
        subs = part.split("&")
        part = subs[sub] if sub < len(subs) else ""
    return unescape(part.strip())


def message_type(segments):
    return field(segments, "MSH", 9)


def control_id(segments):
    return field(segments, "MSH", 10)
