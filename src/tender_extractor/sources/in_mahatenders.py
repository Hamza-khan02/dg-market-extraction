"""Mahatenders (NIC e-procurement) rule extractor.

The detail page is a grid of label/value cells, so every field is "the token after
its label". Tender notices take the value from the page and fall back to the BOQ
workbook when the page says "NA"; result pages carry the bid list and the award.
"""
from __future__ import annotations

from ..extractors.dates import to_date_str, to_datetime_str
from ..extractors.money import amount_or_zero, parse_amount, plain_number
from ..postprocess.defaults import award, lot
from .base import REVIEW, Context, clean_value, cpv_list, lot_cpv_list, register


def _cpvs(ctx: Context, category: str | None, tender_category: str | None) -> list[dict]:
    codes = ctx.lookup("cpv_by_category", category)
    if codes:
        return cpv_list(codes)
    default = ctx.profile.get("cpv_default") or {}
    codes = default.get(tender_category or "") or default.get("Works") or []
    ctx.flag("cpvs", "cpv_category_unmapped", REVIEW,
             f"category {category!r} is not in the provisional CPV table; default used")
    return cpv_list(codes)


def _tender_notice(ctx: Context) -> dict:
    doc = ctx.doc
    get = lambda label: clean_value(doc.after(label))

    reference, tender_id = get("Tender Reference Number"), get("Tender ID")
    title, description = get("Title"), get("Work Description")
    tender_category, category = get("Tender Category"), get("Product Category")
    tender_type = get("Tender Type")
    validity = get("Bid Validity(Days)")
    authority = doc.between("Tender Inviting Authority", ("Tender Creator Details", "Back"))
    authority_name = clean_value(authority[authority.index("Name") + 1]) if "Name" in authority[:-1] else None
    authority_address = clean_value(authority[authority.index("Address") + 1]) if "Address" in authority[:-1] else None

    fields: dict = {
        "notice_no": (reference or "") + (tender_id or "") or None,
        "local_title": title,
        "local_description": description,
        "notice_summary_english": description,
        "document_type_description": tender_type,
        "type_of_procedure_actual": tender_type,
        "category": category,
        "notice_contract_type": ctx.lookup("contract_type_map", tender_category),
        "contract_duration": f"Days {validity}" if validity else None,
        "document_cost": amount_or_zero(get("Tender Fee in ₹")),
        "document_fee": plain_number(get("Processing Fee in ₹")),
        "earnest_money_deposit": plain_number(get("EMD Amount in ₹")),
        "publish_date": to_datetime_str(get("Published Date")),
        "notice_deadline": to_datetime_str(get("Bid Submission End Date")),
        "document_opening_time": to_date_str(get("Bid Opening Date")),
        "document_purchase_start_time": to_date_str(get("Document Download / Sale Start Date")),
        "document_purchase_end_time": to_date_str(get("Document Download / Sale End Date")),
        "pre_bid_meeting_date": to_date_str(get("Pre Bid Meeting Date")),
        "cpvs": _cpvs(ctx, category, tender_category),
        "customer_details": [ctx.customer(
            org_name=get("Organisation Chain"),
            contact_person=authority_name,
            org_address=authority_address,
            postal_code=get("Pincode"),
        )],
    }

    # Value: the page first, then the BOQ workbook from the tender ZIP.
    value = parse_amount(get("Tender Value in ₹"))
    boq = ctx.attach.boq
    if not value and boq.get("total"):
        value = boq["total"]
        ctx.flag("est_amount", "taken_from_boq")
    if value:
        fields["est_amount"] = fields["netbudgetlc"] = float(value)
    else:
        ctx.flag("est_amount", "value_not_on_page_and_boq_unavailable", REVIEW,
                 f"page says 'Tender Value: NA'; attachment status: {ctx.attach.status} ({ctx.attach.detail})")

    # Documentation: "in case of multiple lots in the excel, take each lot separately".
    items = boq.get("items") or []
    if len(items) > 1:
        fields["lot_details"] = [lot(
            lot_number=number,
            lot_actual_number=item.get("sno") or None,
            lot_title=item["description"][:4000],
            lot_title_english=item["description"][:4000],
            lot_description=item["description"],
            lot_description_english=item["description"],
            lot_quantity=item["quantity"] if item.get("quantity") else 1.0,
            lot_quantity_uom=(item.get("unit") or None),
            lot_netbudget_lc=float(item["amount"] or 0.0),
            lot_cpvs=lot_cpv_list(c["cpv_code"] for c in fields["cpvs"]),
        ) for number, item in enumerate(items, start=1)]
    return fields


def _result(ctx: Context) -> dict:
    doc = ctx.doc
    get = lambda label, **kw: clean_value(doc.after(label, **kw))

    tender_id, reference, title = get("Tender ID"), get("Tender Ref No"), get("Tender Title")
    local_title = f"[{title}][{reference}]" if title and reference else title
    # the result list row already shows "[title][reference]" exactly as the samples store it
    head = doc.tokens[:max(doc.index_of("Organisation Chain"), 0)]
    local_title = next((t for t in head if t.startswith("[") and "][" in t), local_title)
    aoc = max(doc.index_of("Contract Date"), 0)
    value = amount_or_zero(get("Contract Value", start=aoc))
    cpvs = cpv_list((ctx.profile.get("cpv_default") or {}).get("ca") or [])

    # "Awarded Bids List": S.No | Bid Number | Bidder Name | Awarded Currency | Awarded Value
    awards = []
    start = doc.index_of("Awarded Bids List")
    if start >= 0:
        header_end = doc.index_of("Awarded Value", start)
        row = doc.tokens[header_end + 1:] if header_end >= 0 else []
        while len(row) >= 5 and row[0].isdigit():
            awards.append(award(
                bidder_name=row[2],
                award_date=to_date_str(get("Contract Date", start=aoc)),
                netawardvaluelc=amount_or_zero(row[4]),
            ))
            row = row[5:]
    if not awards:
        ctx.flag("lot_details", "no_awarded_bid_on_page")

    fields: dict = {
        "notice_no": tender_id,
        "local_title": local_title,
        "est_amount": value,
        "netbudgetlc": value,
        "publish_date": to_datetime_str(get("Updated on", start=aoc)),
        "cpvs": cpvs,
        "customer_details": [ctx.customer(org_name=get("Organisation Chain"))],
    }
    if local_title:
        fields["lot_details"] = [lot(
            lot_number=1, lot_title=local_title, lot_title_english=local_title,
            lot_description=local_title, lot_description_english=local_title,
            lot_netbudget_lc=value, lot_cpvs=lot_cpv_list(c["cpv_code"] for c in cpvs),
            award_details=awards,
        )]
    return fields


@register("in_mahatenders")
def extract(ctx: Context) -> dict:
    return _result(ctx) if ctx.raw.kind == "ca" else _tender_notice(ctx)
