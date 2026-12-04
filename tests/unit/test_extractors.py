"""Dates, amounts and title rules, with strings taken from the client samples."""
from __future__ import annotations

import pytest

from tender_extractor.extractors.dates import to_date_str, to_datetime_str
from tender_extractor.extractors.money import parse_amount, plain_number
from tender_extractor.postprocess.rules import is_placeholder_title, title_case
from tender_extractor.validate.schema_validator import title_placeholders


@pytest.mark.parametrize("text, expected", [
    ("05-Feb-2026 06:00 PM", "2026/02/05 18:00:00"),       # Mahatenders (12-hour clock)
    ("29-Jan-2026 06:55 AM", "2026/01/29 06:55:00"),
    ("12-Jan-2026 12:15 AM", "2026/01/12 00:15:00"),
    ("29/01/2026 14:00", "2026/01/29 14:00:00"),           # IREPS
    ("26 January 2026, 8:49pm", "2026/01/26 20:49:00"),    # Find a Tender
    ("05/03/2026 09:00:00", "2026/03/05 09:00:00"),        # TED
    ("2026-01-29 18:34:59.0", "2026/01/29 18:34:59"),      # IREPS corrigendum
    ("19/02/2026 à 12:00", "2026/02/19 12:00:00"),         # Marches Online
    ("NA", None),
    ("", None),
])
def test_datetime(text, expected):
    assert to_datetime_str(text) == expected


def test_date_only():
    assert to_date_str("06-Feb-2026 12:00 PM") == "2026-02-06"
    assert to_date_str("20 mars 2025") == "2025-03-20"


@pytest.mark.parametrize("text, decimal_comma, expected", [
    ("12,88,494", False, 1288494.0),        # Indian grouping
    ("13,000", False, 13000.0),
    ("£1,334,671.61 excluding VAT", False, 1334671.61),
    ("148 321,00", True, 148321.0),         # TED / France
    ("1.234.567,89", False, 1234567.89),
    ("3997503.82", False, 3997503.82),
    ("INR 5,792,644", False, 5792644.0),
    ("NA", False, None),
    ("Nil", False, None),
])
def test_amounts(text, decimal_comma, expected):
    assert parse_amount(text, decimal_comma=decimal_comma) == expected


def test_plain_number_keeps_decimals():
    assert plain_number("13,000") == "13000"
    assert plain_number("0.00") == "0.00"
    assert plain_number("NA") is None


@pytest.mark.parametrize("phrase", title_placeholders())
def test_every_schema_placeholder_is_detected(phrase):
    assert is_placeholder_title(phrase)


@pytest.mark.parametrize("title", [
    "Borewell submersible pump & motor 7.5 HP (5.5 KW) three phase",
    "Supply of tyres as per BOQ for heavy vehicles of the division",
    "ΔΙΑΚΗΡΥΞΗ ΓΙΑ ΤΗΝ ΣΥΝΤΗΡΗΣΗ ΚΑΙ ΕΠΙΣΚΕΥΗ ΟΧΗΜΑΤΩΝ",
])
def test_real_titles_are_kept(title):
    assert not is_placeholder_title(title)


def test_title_case_matches_samples():
    assert title_case("Consent audit (GMS to NGRL forms)") == "Consent Audit (Gms To Ngrl Forms)"
