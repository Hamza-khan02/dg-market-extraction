"""Locale-aware number parsing.

Handles Indian grouping (``12,88,494``), English (``1,234,567.89``), continental
(``1.234.567,89`` / ``1 234,56 €``) and plain (``3997503.82``) amounts.
"""
from __future__ import annotations

import re

_NUMBER = re.compile(r"[-+]?\d[\d\s.,'   ]*\d|\d")
_NOT_AVAILABLE = {"", "na", "n/a", "nil", "-", "--", "---", "not applicable", "none"}


def parse_amount(text, decimal_comma: bool = False) -> float | None:
    """The first number in ``text`` as a float; ``None`` if there is no number.

    ``decimal_comma`` is the tie-breaker for sources that write ``1.234`` for one
    thousand two hundred thirty-four and ``12,5`` for twelve and a half (France, TED).
    """
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    text = str(text).strip()
    if text.lower() in _NOT_AVAILABLE:
        return None
    m = _NUMBER.search(text)
    if not m:
        return None
    num = re.sub(r"[\s'   ]", "", m.group(0))
    negative = num.startswith("-")
    num = num.lstrip("+-")
    has_comma, has_dot = "," in num, "." in num
    if has_comma and has_dot:
        if num.rfind(",") > num.rfind("."):          # 1.234.567,89
            num = num.replace(".", "").replace(",", ".")
        else:                                        # 1,234,567.89
            num = num.replace(",", "")
    elif has_comma:
        if re.fullmatch(r"\d{1,3}(,\d{2,3})+", num) and not (decimal_comma and re.fullmatch(r"\d+,\d{2}", num)):
            num = num.replace(",", "")               # 12,88,494 or 1,234,567
        elif re.fullmatch(r"\d+,\d{1,2}", num) or decimal_comma:
            num = num.replace(",", ".")              # 12,5
        else:
            num = num.replace(",", "")
    elif has_dot:
        if num.count(".") > 1 or (decimal_comma and re.fullmatch(r"\d{1,3}(\.\d{3})+", num)):
            num = num.replace(".", "")               # 1.234.567
    num = num.rstrip(".")
    try:
        value = float(num)
    except ValueError:
        return None
    return -value if negative else value


def amount_or_zero(text, decimal_comma: bool = False) -> float:
    """Amount fields use ``0.0`` for "not stated" in the client samples."""
    value = parse_amount(text, decimal_comma)
    return float(value) if value is not None else 0.0


def plain_number(text) -> str | None:
    """``"13,000"`` -> ``"13000"``, ``"0.00"`` -> ``"0.00"`` (string fields such as ``earnest_money_deposit``)."""
    if text is None or parse_amount(text) is None:
        return None
    return re.sub(r"[,\s ]", "", str(text)).strip()
