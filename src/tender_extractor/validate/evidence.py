"""Evidence check for AI-filled values.

A value proposed by the language model is accepted only if it can be found in the
source text (directly, or through the evidence snippet the model quotes). Numbers
must equal a number that really appears in the text. Translations are exempt:
they cannot appear verbatim, so they are checked by people (bilingual spot-check).
"""
from __future__ import annotations

import re

from ..extractors.money import parse_amount

_NON_WORD = re.compile(r"\W+", re.UNICODE)
_NUMBER = re.compile(r"\d[\d\s.,'  ]*\d|\d")

TRANSLATION_FIELDS = {"notice_title", "notice_summary_english", "lot_title_english", "lot_description_english"}


def normalise(text) -> str:
    return _NON_WORD.sub("", str(text)).lower()


def numbers_in(text: str) -> set[float]:
    found = set()
    for match in _NUMBER.findall(text or ""):
        for decimal_comma in (False, True):
            value = parse_amount(match, decimal_comma=decimal_comma)
            if value is not None:
                found.add(round(value, 2))
    return found


def is_supported(field: str, value, evidence: str | None, source_text: str) -> bool:
    """True when ``value`` is backed by the source text."""
    if field in TRANSLATION_FIELDS:
        return True
    if value is None or value == "" or value == []:
        return True
    source_norm = normalise(source_text)
    if isinstance(value, bool):
        return bool(evidence) and normalise(evidence) in source_norm
    if isinstance(value, (int, float)):
        return round(float(value), 2) in numbers_in(source_text)
    if isinstance(value, (list, dict)):
        return bool(evidence) and normalise(evidence) in source_norm
    value_norm = normalise(value)
    if value_norm and value_norm in source_norm:
        return True
    return bool(evidence) and len(normalise(evidence)) >= 4 and normalise(evidence) in source_norm
