"""IREPS rule extractor.

The stored page is only the list row plus a small detail box (number, organisation,
closing date, short title, status). The NIT PDF carries the rest, so most fields come
from ``ctx.attach.nit`` (see ``attachments/ireps_nit.py``). Without the PDF the record
is still produced from the page and flagged.
"""
from __future__ import annotations

import re

from ..extractors.dates import parse_datetime, to_date_str, to_datetime_str
from ..extractors.money import amount_or_zero, parse_amount, plain_number
from ..postprocess.defaults import lot
from .base import REVIEW, Context, clean_value, cpv_list, lot_cpv_list, register

_DATE = re.compile(r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$")
_PERIOD = re.compile(r"(\d+)\s*(Day|Week|Month|Year)s?\b", re.I)
_DAYS_PER = {"day": 1, "week": 7, "month": 30, "year": 365}


def _header(nit: dict, *labels: str) -> str | None:
    header = nit.get("header") or {}
    for label in labels:
        if clean_value(header.get(label)):
            return clean_value(header[label])
    return None


def _one_line(text: str | None) -> str | None:
    return re.sub(r"\s+", " ", text).strip() if text else None


def _tidy(text: str | None) -> str:
    """One line, without the unmatched "]" IREPS leaves at the end of item descriptions."""
    text = _one_line(text) or ""
    while text.endswith("]") and text.count("]") > text.count("["):
        text = text[:-1].rstrip()
    return re.sub(r"\s+:\s*", ": ", text)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _contract_duration(nit: dict) -> str | None:
    """The longest completion period, written as the Indian samples write it ("Days 60").

    Works tenders state "Period of Completion"; supply tenders state "Completion : Within
    60 Days" in the delivery table. A fixed date ("On or before 15-MAR-26") is not a period.
    The offer validity ("Validity of Offer (Days)") is how long the bid is binding, not the
    contract, so it is not used.
    """
    texts = [_header(nit, "Period of Completion") or ""]
    for row in nit.get("delivery") or []:
        parts = re.split(r"Completion\s*:", row["delivery"], maxsplit=1, flags=re.I)
        if len(parts) == 2:
            texts.append(parts[1])
    periods = []
    for text in texts:
        found = _PERIOD.search(text)
        if found and int(found.group(1)) > 0:
            periods.append((int(found.group(1)), found.group(2).lower()))
    if not periods:
        return None
    count, unit = max(periods, key=lambda p: p[0] * _DAYS_PER[p[1]])
    return f"{unit.capitalize()}s {count}"


def _delivery_lines(nit: dict) -> list[str]:
    lines = []
    for row in nit.get("delivery") or []:
        scope = row["applies_to"] or "For all items"
        text = f"Delivery ({scope}): {_tidy(row['delivery'])}"
        if row.get("terms"):
            text += f". {_tidy(row['terms'])}"
        lines.append(text.rstrip(".") + ".")
    return lines


def _description(nit: dict) -> str | None:
    """Readable item details: what is bought, how many, for whom, and by when."""
    blocks = []
    if nit.get("format") == "supply":
        for item in nit.get("items") or []:
            lines = [f"Item {item['sno']}: {_tidy(item.get('description'))}".rstrip(": ")]
            facts = []
            if item.get("quantity"):
                facts.append(f"Quantity: {_number(item['quantity'])} {item.get('unit') or ''}".strip())
            if item.get("consignee"):
                facts.append("Consignee: " + ", ".join(x for x in (item["consignee"], item.get("state")) if x))
            if item.get("estimated_rate"):
                facts.append(f"Estimated rate: {item.get('currency') or 'INR'} {item['estimated_rate']:,.2f}")
            if facts:
                lines.append(". ".join(facts) + ".")
            blocks.append("\n".join(lines))
    elif nit.get("format") == "works":
        name = _header(nit, "Name of Work")
        if name:
            blocks.append(f"Name of work: {_tidy(name)}")
        for schedule in nit.get("schedules") or []:
            line = f"Schedule {_tidy(schedule['title'])}"
            if schedule.get("amount"):
                line += f" (INR {schedule['amount']:,.2f})"
            works = "; ".join(_tidy(i["description"]) for i in schedule["items"] if i.get("description"))
            blocks.append(f"{line}: {works}" if works else line)
        completion = _header(nit, "Period of Completion")
        if completion:
            blocks.append(f"Period of completion: {completion}")
    delivery = _delivery_lines(nit)
    if delivery:
        blocks.append("\n".join(delivery))
    return "\n\n".join(blocks) or None


def _eligibility(nit: dict) -> str | None:
    """The eligibility conditions as numbered points under their sub-headings."""
    lines, group = [], None
    for condition in nit.get("eligibility") or []:
        if condition.get("group") and condition["group"] != group:
            group = condition["group"]
            lines.append(("\n" if lines else "") + f"{group}:")
        text = _tidy(condition["text"])
        if "mandatory" in (condition.get("documents") or "").lower():
            text += " (supporting documents mandatory)"
        lines.append(f"{condition['sno']}. {text}")
    return "\n".join(lines) or None


def _lots(nit: dict, cpvs: list[dict], contract_type_of) -> list[dict]:
    lot_cpvs = lot_cpv_list(c["cpv_code"] for c in cpvs)
    lots = []
    if nit.get("format") == "supply":
        for item in nit.get("items") or []:
            description = _tidy(item.get("description"))
            title = re.sub(r"^\(\s*|\s*\)$", "", item.get("item_ref") or "").strip() or (item.get("description") or "")
            if not title:
                continue
            item_type = re.sub(r"\s*\([YN]\)\s*$", "", item.get("item_type") or "").strip()
            lots.append(lot(
                lot_number=len(lots) + 1,
                lot_actual_number=item.get("pl_code") or None,
                lot_title=title[:4000], lot_title_english=title[:4000],
                lot_description=description or None, lot_description_english=description or None,
                lot_contract_type_actual=item_type or None,
                contract_type=contract_type_of(item_type),
                lot_quantity=item["quantity"] if item.get("quantity") else 1.0,
                lot_quantity_uom=(item.get("unit") or None),
                lot_grossbudget_lc=float(item.get("estimated_rate") or 0.0),
                lot_cpvs=lot_cpvs,
            ))
    elif nit.get("format") == "works":
        for schedule in nit.get("schedules") or []:
            description = "; ".join(_tidy(i["description"]) for i in schedule["items"] if i.get("description"))
            lots.append(lot(
                lot_number=len(lots) + 1,
                lot_title=schedule["title"][:4000], lot_title_english=schedule["title"][:4000],
                lot_description=description or None, lot_description_english=description or None,
                lot_grossbudget_lc=float(schedule.get("amount") or 0.0),
                lot_cpvs=lot_cpvs,
            ))
    return lots


@register("in_ireps")
def extract(ctx: Context) -> dict:
    doc, nit = ctx.doc, ctx.attach.nit
    get = lambda label: clean_value(doc.after(label))

    # list row: organisation | number | title | status | work area | closing date | state
    first = max(doc.index_of("Tender No"), 0)
    row = doc.tokens[:first]
    closing_at = next((i for i, token in enumerate(row) if _DATE.match(token)), -1)
    work_area = clean_value(row[closing_at - 1]) if closing_at >= 1 else None

    notice_no = get("Tender No") or (row[1] if len(row) > 1 else None)
    short_title = get("Tender Title") or (row[2] if len(row) > 2 else None)
    deadline = get("Closing Date/Time") or (row[closing_at] if closing_at >= 0 else None)
    contract_type_of = lambda value: ctx.lookup("contract_type_map", value)
    pdf_contract_type = _header(nit, "Contract type", "Contract Type")
    contract_type = contract_type_of(work_area) or contract_type_of(pdf_contract_type)

    default_cpv = (ctx.profile.get("cpv_default") or {})
    cpvs = cpv_list(default_cpv.get(contract_type or "Supply") or default_cpv.get("Supply") or [])
    ctx.flag("cpvs", "cpv_needs_classification", REVIEW,
             "IREPS has no CPV at source (client uses AutoCPV); a broad default was written")

    fields: dict = {
        "notice_no": notice_no,
        "local_title": short_title,
        "notice_deadline": to_datetime_str(deadline),
        "document_type_description": get("Tender Status"),
        "contract_type_actual": work_area or pdf_contract_type,
        "notice_contract_type": contract_type,
        "cpvs": cpvs,
    }
    org_name = get("Dept/Rly") or (row[0] if row else None) or nit.get("org_name")
    contact_person = None

    if nit.get("status") == "ok":
        items = nit.get("items") or []
        # the samples use the full item description as the title (the page title is cut short)
        full_title = _one_line(items[0]["description"]) if items and items[0].get("description") else None
        fields["local_title"] = full_title or _header(nit, "Tender Title", "Name of Work") or short_title
        description = _description(nit)
        fields["local_description"] = description
        fields["notice_summary_english"] = description
        fields["eligibility"] = _eligibility(nit)

        published = _header(nit, "Publishing Date / Time", "Date Time Of Uploading Tender")
        fields["publish_date"] = to_datetime_str(published)
        fields["pre_bid_meeting_date"] = to_date_str(_header(nit, "Pre-Bid Conference Date Time"))
        fields["document_cost"] = amount_or_zero(_header(nit, "Tender Doc. Cost (INR)", "Tender Doc. Cost (Rs.)"))
        fields["earnest_money_deposit"] = plain_number(_header(nit, "Earnest Money (INR)", "Earnest Money (Rs.)"))
        fields["contract_duration"] = _contract_duration(nit)

        value = parse_amount(_header(nit, "Advertised Value"))
        if not value:       # supply tenders: quantity x estimated rate, when the rate is published
            value = sum((i.get("estimated_rate") or 0) * (i.get("quantity") or 1) for i in items) or None
        if value:
            fields["est_amount"] = fields["netbudgetlc"] = float(value)
        else:
            ctx.flag("est_amount", "value_not_published", detail="NIT PDF shows no advertised value / estimated rate")

        states = list(dict.fromkeys(i["state"] for i in items if i.get("state")))
        if states:
            fields["performance_state"] = [{"performance_state": s} for s in states]
        contact_person = items[0].get("consignee") if items else None
        lots = _lots(nit, cpvs, contract_type_of)
        if lots:
            fields["lot_details"] = lots
    else:
        ctx.flag("local_description", "nit_pdf_unavailable", REVIEW,
                 f"item details, publish time, EMD and value come from the NIT PDF ({ctx.attach.status}: {ctx.attach.detail})")

    if not fields.get("performance_state") and org_name:
        zone_state = ctx.lookup("state_by_zone", org_name.split("/")[-1].strip())
        if zone_state:
            fields["performance_state"] = [{"performance_state": zone_state}]

    # Amendment: the notice date is the date of the latest corrigendum on the page.
    if ctx.raw.kind == "amd":
        corrigenda = [t for t in doc.tokens[doc.index_of("Corrigenda"):] if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}", t)]
        if corrigenda:
            fields["publish_date"] = to_datetime_str(corrigenda[-1][:19])

    if not fields.get("publish_date"):
        crawled = parse_datetime(ctx.raw.crawled_at[:10]) if ctx.raw.crawled_at else None
        if crawled:
            fields["publish_date"] = to_datetime_str(crawled)
            fields["is_publish_assumed"] = True
            ctx.flag("publish_date", "publish_date_assumed_from_crawl_date")

    fields["customer_details"] = [ctx.customer(org_name=org_name, contact_person=contact_person)]
    return fields
