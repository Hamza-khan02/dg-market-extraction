"""AI step contract (with MockLLM), evidence check, repair retry and routing."""
from __future__ import annotations

from tender_extractor.ai.llm_client import MockLLM, NullLLM
from tender_extractor.ingest.loader import RawRecord
from tender_extractor.pipeline import process_record
from tender_extractor.validate.evidence import is_supported
from tender_extractor.validate.schema_validator import validate_record

PAGE = """<table><tr><td>Basic Details</td></tr>
<tr><td>Organisation Chain</td><td>Public Works Division Miraj</td></tr>
<tr><td>Tender Reference Number</td><td>NIT 67</td></tr><tr><td>Tender ID</td><td>2026_PWD_1_1</td></tr>
<tr><td>Tender Type</td><td>Open Tender</td></tr><tr><td>Tender Category</td><td>Works</td></tr>
<tr><td>Tender Fee in ₹</td><td>590</td></tr><tr><td>EMD Amount in ₹</td><td>13,000</td></tr>
<tr><td>Title</td><td>Road repair at Sangli</td></tr><tr><td>Work Description</td><td>Road repair at Sangli</td></tr>
<tr><td>Tender Value in ₹</td><td>NA</td></tr><tr><td>Product Category</td><td>Civil Works</td></tr>
<tr><td>Bid Validity(Days)</td><td>60</td></tr><tr><td>Pincode</td><td>416410</td></tr>
<tr><td>Published Date</td><td>29-Jan-2026 06:55 PM</td></tr>
<tr><td>Bid Submission End Date</td><td>05-Feb-2026 06:00 PM</td></tr></table>"""


def raw(**kw) -> RawRecord:
    base = dict(notice_text=PAGE, notice_url="https://mahatenders.gov.in/x", attachments=[],
                script_name="in_mahatenders_spn", crawled_at="2026-01-30T04:06:18+00:00", source_file="test.json")
    base.update(kw)
    return RawRecord(**base)


def test_evidence_check():
    assert is_supported("est_amount", 1288494.0, None, "Tender Value in ₹ | 12,88,494")
    assert not is_supported("est_amount", 999999.0, None, "Tender Value in ₹ | 12,88,494")
    assert is_supported("eligibility", "Valid GST registration", "Valid GST registration", "... Valid GST registration ...")
    assert is_supported("notice_title", "Road Repair", None, "Rasta durusti")       # translations are checked by people


def test_rules_only_record_is_schema_valid_and_flags_missing_value(settings):
    result = process_record(raw(), settings, NullLLM())
    assert not result.schema_errors
    assert result.record["notice_deadline"] == "2026/02/05 18:00:00"
    assert result.record["earnest_money_deposit"] == "13000"
    assert result.status == "review"
    assert any(r["reason"] == "value_not_on_page_and_boq_unavailable" for r in result.review_reasons)


def test_hallucinated_amount_is_rejected(settings):
    llm = MockLLM({"fields": {"est_amount": {"value": 5000000.0, "evidence": "Tender Value 50 lakh"}}})
    result = process_record(raw(), settings, llm)
    assert result.record["est_amount"] == 0.0
    assert any(f.reason == "ai_value_without_evidence" and f.field == "est_amount" for f in result.flags)
    assert llm.prompts and "Road repair at Sangli" in llm.prompts[0]


def test_supported_ai_value_is_accepted(settings):
    page = PAGE.replace("<td>NA</td>", "<td>Not stated here</td>") + "<p>Estimated cost Rs 12,88,494</p>"
    llm = MockLLM({"fields": {"est_amount": {"value": 1288494.0, "evidence": "Estimated cost Rs 12,88,494"}}})
    result = process_record(raw(notice_text=page), settings, llm)
    assert result.record["est_amount"] == 1288494.0
    assert any(f.reason == "filled_by_ai" for f in result.flags)


def test_invalid_enum_triggers_one_repair(settings):
    answers = [
        {"fields": {"notice_contract_type": {"value": "Construction", "evidence": "Works"}}},   # not in the enum
        {"fields": {"notice_contract_type": {"value": "Works", "evidence": "Works"}}},
    ]
    llm = MockLLM(answers)
    page = PAGE.replace("<td>Works</td>", "<td>Construction Works</td>")      # rules cannot map this category
    result = process_record(raw(notice_text=page), settings, llm)
    assert len(llm.prompts) == 2 and "failed validation" in llm.prompts[1]
    assert result.record["notice_contract_type"] == "Works"
    assert not result.schema_errors


def test_llm_outage_routes_to_review(settings):
    def broken(prompt, schema):
        raise TimeoutError("provider timeout")

    result = process_record(raw(), settings, MockLLM(broken))
    assert any(r["reason"] == "llm_unavailable" for r in result.review_reasons)


def test_unknown_source_goes_to_review(settings):
    result = process_record(raw(script_name="xx_unknownportal_spn"), settings)
    assert result.status == "review"
    assert any(r["reason"] == "unknown_source" for r in result.review_reasons)


def test_validator_reports_field_and_path():
    errors = validate_record({"notice_type": 99})
    fields = {e.field for e in errors}
    assert "notice_type" in fields and "cpvs" in fields
