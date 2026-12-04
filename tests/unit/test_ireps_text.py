"""Rejoining PDF line breaks, and the IREPS text fields built from the NIT tables."""
from __future__ import annotations

from collections import Counter

from tender_extractor.attachments.linebreaks import join_lines, join_texts, joins
from tender_extractor.sources.in_ireps import _contract_duration, _description, _eligibility, _tidy

NO_VOCAB = Counter()


def line(text: str, x1: float, x0: float = 100.0) -> dict:
    return {"text": text, "x0": x0, "x1": x1}


# --- line breaks (real cases from the IREPS PDFs) -----------------------------------------

def test_word_cut_at_the_cell_edge_is_rejoined():
    assert joins("maximum outer d", "iameter: 142 mm", NO_VOCAB)
    assert joins("[ Warranty Peri", "od: 30 Months", NO_VOCAB)
    assert joins("PL NO., DESCRIPT", "ION, DRG / SPEC NO", NO_VOCAB)
    assert joins("as per A", "nnexure attached", NO_VOCAB)          # procurement word list


def test_break_between_words_keeps_the_space():
    assert not joins("415 Volt, 50 Hz, Discharge", "capacity 3.33 LPH", NO_VOCAB)
    assert not joins("right to procure the", "material only", NO_VOCAB)
    assert not joins("supplying to", "RDSO approved firms", NO_VOCAB)  # lower case then capital


def test_punctuation_and_numbers():
    assert joins("Discharge head: 1", "10 meter", NO_VOCAB)
    assert joins("SSE/", "EL/(SOUTH)/KGP", NO_VOCAB)
    assert joins("Jhansi sub-", "division", NO_VOCAB)
    assert joins("value Rs 240,", "000 only", NO_VOCAB)
    assert not joins("three phase,", "415 Volt", NO_VOCAB)


def test_word_seen_whole_in_the_document_counts_as_known():
    assert joins("Mestero", "lone 25mg Tab", Counter({"mesterolone": 2}))


def test_line_ending_short_of_the_cell_edge_is_a_word_boundary():
    full = [line("to be delivered with", x1=400.0), line("in 30 days", x1=160.0)]
    short = [line("to be delivered with", x1=300.0), line("in 30 days", x1=160.0)]
    assert join_lines(full, right_edge=400.0, vocab=NO_VOCAB) == "to be delivered within 30 days"
    assert join_lines(short, right_edge=400.0, vocab=NO_VOCAB) == "to be delivered with in 30 days"


def test_value_split_over_a_page_break():
    assert join_texts("check bidders pa", "st performance", NO_VOCAB) == "check bidders past performance"


# --- IREPS fields ------------------------------------------------------------------------

def test_contract_duration_is_the_completion_period_not_the_offer_validity():
    validity_only = {"header": {"Validity of Offer ( Days)": "60"}}
    assert _contract_duration(validity_only) is None
    delivery = {"header": {}, "delivery": [
        {"delivery": "Commencement : Within 21 Days of issue of Contract, Completion : Within 60 Days thereafter"}]}
    assert _contract_duration(delivery) == "Days 60"
    assert _contract_duration({"header": {"Period of Completion": "24 Months"}}) == "Months 24"
    fixed_date = {"header": {}, "delivery": [{"delivery": "Completion : On or before 15-MAR-26"}]}
    assert _contract_duration(fixed_date) is None
    two = {"header": {}, "delivery": [{"delivery": "Completion : Within 30 Days"},
                                      {"delivery": "Completion : Within 2 Months thereafter"}]}
    assert _contract_duration(two) == "Months 2"


def test_tidy_removes_the_unmatched_closing_bracket():
    assert _tidy("Mesterolone 25mg Tab ]") == "Mesterolone 25mg Tab"
    assert _tidy("pump [ Warranty Period: 30 Months ] ]") == "pump [ Warranty Period: 30 Months ]"


def test_description_is_built_from_items_and_delivery():
    nit = {
        "format": "supply",
        "items": [{"sno": 1, "description": "Borewell pump 7.5 HP [ Warranty Period: 30 Months ] ]",
                   "quantity": 7.0, "unit": "Numbers", "consignee": "SSE/EL/(SOUTH)/KGP, SER",
                   "state": "West Bengal", "estimated_rate": None, "currency": "INR"}],
        "delivery": [{"applies_to": "For all items", "terms": "",
                      "delivery": "Commencement : Within 0 Days of issue of Contract, Completion : Within 45 Days thereafter"}],
    }
    assert _description(nit) == (
        "Item 1: Borewell pump 7.5 HP [ Warranty Period: 30 Months ]\n"
        "Quantity: 7 Numbers. Consignee: SSE/EL/(SOUTH)/KGP, SER, West Bengal.\n\n"
        "Delivery (For all items): Commencement: Within 0 Days of issue of Contract, "
        "Completion: Within 45 Days thereafter."
    )


def test_eligibility_is_a_numbered_list_under_its_heading():
    nit = {"eligibility": [
        {"group": "Special Eligibility Criteria", "sno": 1, "text": "Proven sources only.", "documents": "Allowed (Mandatory)"},
        {"group": "Special Eligibility Criteria", "sno": 2, "text": "Quote as per specification.", "documents": "Not Allowed"},
        {"group": "Standard Financial Criteria", "sno": 1, "text": "Turnover of V/N.", "documents": ""},
    ]}
    assert _eligibility(nit) == (
        "Special Eligibility Criteria:\n"
        "1. Proven sources only. (supporting documents mandatory)\n"
        "2. Quote as per specification.\n"
        "\nStandard Financial Criteria:\n"
        "1. Turnover of V/N."
    )
    assert _eligibility({"eligibility": []}) is None
