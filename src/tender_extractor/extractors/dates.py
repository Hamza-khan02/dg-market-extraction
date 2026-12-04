"""Date parsing and the two output formats the schema allows.

* datetime fields (``publish_date``, ``notice_deadline``...): ``YYYY/MM/DD HH:MM:SS``
* date fields (``document_opening_time``, ``pre_bid_meeting_date``...): ``YYYY-MM-DD``

Source portals are day-first. 12-hour times ("06:00 PM") are converted properly.
"""
from __future__ import annotations

import re
from datetime import datetime

_MONTHS = {
    # English
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9,
    "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12,
    "december": 12,
    # French
    "janvier": 1, "janv": 1, "février": 2, "fevrier": 2, "févr": 2, "fevr": 2, "mars": 3,
    "avril": 4, "avr": 4, "mai": 5, "juin": 6, "juillet": 7, "juil": 7, "août": 8, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12, "déc": 12,
}

_TIME = r"(?:(?:\s*(?:,|-|à|a|at|T)?\s*)(?P<h>\d{1,2})\s*(?:[:h.]\s*(?P<mi>\d{2}))?(?:\s*:\s*(?P<s>\d{2}))?\s*(?P<ap>am|pm|a\.m\.|p\.m\.)?)?"
_NUMERIC = re.compile(r"(?<!\d)(?P<d>\d{1,2})\s*[/.\-]\s*(?P<m>\d{1,2})\s*[/.\-]\s*(?P<y>\d{4}|\d{2})(?!\d)" + _TIME, re.I)
_ISO = re.compile(r"(?<!\d)(?P<y>\d{4})\s*[/\-]\s*(?P<m>\d{1,2})\s*[/\-]\s*(?P<d>\d{1,2})(?!\d)" + _TIME, re.I)
_NAMED = re.compile(r"(?<!\d)(?P<d>\d{1,2})(?:er|st|nd|rd|th)?[\s\-]+(?P<mon>[A-Za-zéûôÉ]{3,9})\.?,?[\s\-]+(?P<y>\d{4})(?!\d)" + _TIME, re.I)

DATETIME_FORMAT = "%Y/%m/%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"


def _build(m: re.Match, month: int) -> datetime | None:
    year = int(m.group("y"))
    if year < 100:
        year += 2000
    hour = minute = second = 0
    if m.group("h") is not None and (m.group("mi") is not None or m.group("ap")):
        hour = int(m.group("h"))
        minute = int(m.group("mi") or 0)
        second = int(m.group("s") or 0)
        ap = (m.group("ap") or "").lower().replace(".", "")
        if ap == "pm" and hour < 12:
            hour += 12
        elif ap == "am" and hour == 12:
            hour = 0
    try:
        return datetime(year, month, int(m.group("d")), hour, minute, second)
    except ValueError:
        return None


def parse_datetime(text: str | None) -> datetime | None:
    """First date (with optional time) found in ``text``; ``None`` if there is none."""
    if not text:
        return None
    text = str(text).replace("\xa0", " ")
    m = _ISO.search(text)
    if m:
        return _build(m, int(m.group("m")))
    m = _NUMERIC.search(text)
    if m:
        return _build(m, int(m.group("m")))
    m = _NAMED.search(text)
    if m:
        month = _MONTHS.get(m.group("mon").lower())
        if month:
            return _build(m, month)
    return None


def to_datetime_str(value) -> str | None:
    """``YYYY/MM/DD HH:MM:SS`` or ``None``."""
    dt = value if isinstance(value, datetime) else parse_datetime(value)
    return dt.strftime(DATETIME_FORMAT) if dt else None


def to_date_str(value) -> str | None:
    """``YYYY-MM-DD`` or ``None``."""
    dt = value if isinstance(value, datetime) else parse_datetime(value)
    return dt.strftime(DATE_FORMAT) if dt else None
