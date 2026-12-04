"""Regression tests on the client's 630 sample records (offline: cached attachments only)."""
from __future__ import annotations

import pytest

from tender_extractor.evaluate.compare import accuracy
from tender_extractor.evaluate.runner import by_source, evaluate, run_records
from tender_extractor.ingest.dedup import deduplicate
from tender_extractor.validate.schema_validator import validate_record

pytestmark = pytest.mark.gold


def test_all_samples_pass_the_schema(gold_records):
    assert len(gold_records) == 630
    assert [r.raw.ref for r in gold_records if validate_record(r.gold)] == []


def test_france_recrawl_is_deduplicated(gold_records):
    france_ca = [r for r in gold_records if r.raw.source_file.startswith("fr_marcheson_ca")]
    unique, dropped = deduplicate(france_ca)
    assert (len(france_ca), len(unique)) == (80, 21)


@pytest.fixture(scope="module")
def evaluated(gold_records, settings):
    records, _ = deduplicate(gold_records)
    return evaluate(records, run_records(records, settings, workers=4))


def test_every_record_is_valid_or_explained(evaluated):
    for item in evaluated:
        result = item.result
        if result.status == "valid":
            assert not result.schema_errors, item.loaded.raw.ref
        else:
            assert result.review_reasons, item.loaded.raw.ref


def test_valid_output_passes_schema(evaluated):
    assert all(not validate_record(i.result.record) for i in evaluated if i.result.status == "valid")


def test_ireps_text_fields_are_readable(evaluated):
    """Description and eligibility come from the PDF tables, not the page text with mixed columns."""
    checked = 0
    for item in evaluated:
        result = item.result
        if not item.loaded.raw.script_name.startswith("in_ireps") or result.attachment.status != "ok":
            continue
        checked += 1
        record = result.record
        description, eligibility = record["local_description"] or "", record["eligibility"] or ""
        assert description.startswith(("Item 1:", "Name of work:")), item.loaded.raw.ref
        assert "PL Code" not in description and "S.No" not in description, item.loaded.raw.ref
        assert "TemplateCondition" not in eligibility and "S.No" not in eligibility, item.loaded.raw.ref
        assert record["notice_summary_english"] == description
    assert checked == 50


# Minimum accuracy per (source, field). Guards against regressions; raise as the engine improves.
FLOORS = {
    ("in_mahatenders_spn", "est_amount"): 1.0,
    ("in_mahatenders_spn", "notice_no"): 1.0,
    ("in_mahatenders_spn", "earnest_money_deposit"): 0.95,
    ("in_mahatenders_ca", "award_details.bidder_name"): 1.0,
    ("in_ireps_spn", "notice_deadline"): 1.0,
    ("in_ireps_spn", "local_title"): 0.95,
    ("gb_findtenserv_ca", "notice_no"): 1.0,
    ("gb_findtenserv_ca", "customer_details.org_name"): 0.95,
    ("gb_findtenserv_ca", "award_details.bidder_name"): 0.9,
    ("gb_findtenserv_ca", "cpvs"): 0.95,
    ("eu_tedeuropa_spn", "cpvs"): 0.95,
    ("eu_tedeuropa_ca", "identifier"): 0.95,
    ("eu_tedeuropa_spn", "customer_details.org_name"): 0.85,   # 3 samples name the e-sender, not the buyer
    ("fr_marcheson_spn", "local_title"): 1.0,
    ("fr_marcheson_spn", "notice_no"): 1.0,
}


@pytest.mark.parametrize("source, field", sorted(FLOORS))
def test_accuracy_floor(evaluated, source, field):
    row = by_source(evaluated)[source][field]
    assert accuracy(row) >= FLOORS[(source, field)], row
