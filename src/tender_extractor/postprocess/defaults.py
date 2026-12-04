"""Empty output structures.

Key order and "empty" values follow the client samples exactly: amounts are ``0.0``
(never ``null``), free-text fields are ``null``, lists are ``[]``, flags are ``false``.
The two keys ``is_publish_on_gec`` and ``is_lot_default`` are not in ``schema.json``
but every sample record carries them, so the engine emits them too.
"""
from __future__ import annotations

import copy

_RECORD = {
    "additional_source_id": None, "additional_source_name": None, "additional_tender_url": None,
    "attachments": [], "bidding_response_method": "Not Available", "category": None,
    "class_at_source": "OTHERS", "class_codes_at_source": None, "class_title_at_source": None,
    "completed_steps": None, "contract_duration": None, "contract_type_actual": None,
    "cpv_at_source": None, "cpvs": [], "crawled_at": None, "currency": None, "custom_tags": [],
    "customer_details": [], "dispatch_date": None, "document_cost": 0.0, "document_fee": None,
    "document_opening_time": None, "document_purchase_end_time": None,
    "document_purchase_start_time": None, "document_type_description": None,
    "earnest_money_deposit": None, "eligibility": None, "est_amount": 0.0, "funding_agencies": [],
    "grossbudgeteuro": 0.0, "grossbudgetlc": 0.0, "identifier": None, "is_deadline_assumed": False,
    "is_lot_default": False, "is_publish_assumed": False, "is_publish_on_gec": True,
    "local_description": None, "local_title": None, "lot_details": [], "main_language": None,
    "netbudgeteuro": 0.0, "netbudgetlc": 0.0, "notice_contract_type": None, "notice_deadline": None,
    "notice_no": None, "notice_summary_english": None, "notice_text": None, "notice_title": None,
    "notice_type": None, "notice_url": None, "performance_country": [], "performance_state": [],
    "pre_bid_meeting_date": None, "procurement_method": None, "project_name": None,
    "publish_date": None, "related_tender_id": None, "script_name": None, "source_of_funds": "Own",
    "tender_award_date": None, "tender_cancellation_date": None, "tender_contract_end_date": None,
    "tender_contract_number": None, "tender_contract_start_date": None, "tender_criteria": [],
    "tender_id": None, "tender_is_canceled": False, "tender_max_quantity": 0.0,
    "tender_min_quantity": 0.0, "tender_quantity": None, "tender_quantity_uom": None,
    "type_of_procedure": "Other", "type_of_procedure_actual": None, "vat": 0.0,
}

_CUSTOMER = {
    "contact_person": None, "customer_main_activity": None, "customer_nuts": None,
    "org_address": None, "org_city": None, "org_country": None, "org_description": None,
    "org_email": None, "org_fax": None, "org_language": None, "org_name": None,
    "org_parent_id": 0, "org_phone": None, "org_state": None, "org_type": 0, "org_website": None,
    "postal_code": None, "type_of_authority_code": None,
}

_LOT = {
    "award_details": [], "contract_duration": None, "contract_end_date": None,
    "contract_number": None, "contract_start_date": None, "contract_type": None,
    "lot_actual_number": None, "lot_award_date": None, "lot_cancellation_date": None,
    "lot_class_codes_at_source": None, "lot_contract_type_actual": None, "lot_cpv_at_source": None,
    "lot_cpvs": [], "lot_criteria": [], "lot_description": None, "lot_description_english": None,
    "lot_grossbudget": 0.0, "lot_grossbudget_lc": 0.0, "lot_is_canceled": False,
    "lot_max_quantity": 0.0, "lot_min_quantity": 0.0, "lot_netbudget": 0.0, "lot_netbudget_lc": 0.0,
    "lot_number": 1, "lot_nuts": None, "lot_quantity": 1.0, "lot_quantity_uom": None,
    "lot_title": None, "lot_title_english": None, "lot_vat": 0.0,
}

_AWARD = {
    "address": None, "award_date": None, "award_quantity": 0.0, "bid_recieved": None,
    "bidder_country": None, "bidder_name": None, "contract_duration": None,
    "final_estimated_value": 0.0, "grossawardvalueeuro": 0.0, "grossawardvaluelc": 0.0,
    "initial_estimated_value": 0.0, "netawardvalueeuro": 0.0, "netawardvaluelc": 0.0,
    "notes": None, "winner_group_name": None,
}

RECORD_KEYS = tuple(_RECORD)
EMPTY_VALUES = (None, "", [], {}, 0, 0.0, False)


def _make(template: dict, values: dict) -> dict:
    out = copy.deepcopy(template)
    unknown = set(values) - set(template)
    if unknown:
        raise KeyError(f"unknown field(s): {sorted(unknown)}")
    out.update(values)
    return out


def empty_record(**values) -> dict:
    return _make(_RECORD, values)


def customer(**values) -> dict:
    return _make(_CUSTOMER, values)


def lot(**values) -> dict:
    return _make(_LOT, values)


def award(**values) -> dict:
    return _make(_AWARD, values)


def is_empty(value) -> bool:
    """True for the sample conventions of "no value" (null, "", [], 0.0, false)."""
    return value is None or value == "" or value == [] or value == {} or value is False or (
        isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0)
