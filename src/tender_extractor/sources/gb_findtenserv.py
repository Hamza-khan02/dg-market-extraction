"""UK Find a Tender rule extractor.

Page header (both families):
    <Tender|Award|Contract> | <title> | <buyer> | <notice type> | Notice identifier: ... | Published <date>

Procurement Act notices (UK*) use plain labels ("Reference", "Description",
"Contract value", "Supplier", "Procedure type", "Contracting authority").
EU-style forms (F*) use numbered sections ("II.1.1) Title", "II.1.2) Main CPV code"...).
"""
from __future__ import annotations

import re

from ..extractors.dates import to_date_str, to_datetime_str
from ..extractors.money import parse_amount
from ..ingest.html_clean import CleanDoc
from ..postprocess.defaults import award, lot
from .base import Context, clean_value, cpv_list, lot_cpv_list, register

_CPV = re.compile(r"^(\d{8})\s*-\s*(.+)$")
_EMAIL = re.compile(r"^[\w.+'-]+@[\w-]+(\.[\w-]+)+$")
_POSTCODE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}$", re.I)
_MONEY_EXCL = re.compile(r"£\s?([\d,]+(?:\.\d+)?)\s+excluding VAT", re.I)
_MONEY_INCL = re.compile(r"£\s?([\d,]+(?:\.\d+)?)\s+including VAT", re.I)
_PERIOD = re.compile(r"^(\d{1,2} \w+ \d{4}) to (\d{1,2} \w+ \d{4})$")


def _cpvs_in(tokens: list[str]) -> list[tuple[str, str]]:
    out = []
    for token in tokens:
        m = _CPV.match(token)
        if m and m.group(1) not in [c for c, _ in out]:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _org_block(tokens: list[str]) -> dict:
    """Name/address/email/website/region of an organisation block (PA notices)."""
    info: dict = {"lines": []}
    if not tokens:
        return info
    info["org_name"] = tokens[0]
    i = 1
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if t in ("Email:", "Email"):
            info.setdefault("org_email", nxt if _EMAIL.match(nxt) else None); i += 2; continue
        if t in ("Website:", "Website"):
            info.setdefault("org_website", nxt); i += 2; continue
        if t.startswith("Region:"):
            info.setdefault("customer_nuts", t.split(":", 1)[1].strip()); i += 1; continue
        if t.startswith("Contact name:"):
            info.setdefault("contact_person", t.split(":", 1)[1].strip()); i += 1; continue
        if t.startswith("Telephone:"):
            info.setdefault("org_phone", t.split(":", 1)[1].strip() or nxt); i += 1; continue
        if t.startswith("Organisation type:"):
            info.setdefault("type_of_authority_code", t.split(":", 1)[1].strip()); i += 1; continue
        if ":" in t or t in ("/",):
            i += 1; continue
        info["lines"].append(t)
        i += 1
    lines = info.pop("lines")
    if lines and lines[-1] == "United Kingdom":
        lines = lines[:-1]
    if lines and _POSTCODE.match(lines[-1]):
        info["postal_code"] = lines[-1]
        if len(lines) >= 2:
            info["org_city"] = lines[-2]
    if lines:
        info["org_address"] = " ".join(lines)[:250]
    return info


def _header(doc: CleanDoc) -> dict:
    tokens = doc.tokens
    out = {"title": tokens[1] if len(tokens) > 1 else None, "buyer": tokens[2] if len(tokens) > 2 else None,
           "notice_type_text": None, "notice_no": None, "published": None}
    for t in tokens[:30]:
        if t.startswith("Notice identifier:"):
            out["notice_no"] = t.split(":", 1)[1].strip()
        elif t.startswith("Published "):
            out["published"] = t[len("Published "):]
        elif re.match(r"^(UK\d+|F\d+):", t) and not out["notice_type_text"]:
            out["notice_type_text"] = t.split(" - Procurement Act")[0].strip()
    return out


def _published(text: str | None) -> str | None:
    if not text:
        return None
    m = re.match(r"(\d{1,2} \w+ \d{4}),\s*(\d{1,2}):(\d{2})\s*(am|pm)", text, re.I)
    if m:
        return to_datetime_str(f"{m.group(1)} {m.group(2)}:{m.group(3)} {m.group(4)}")
    return to_datetime_str(text)


# ---------------------------------------------------------------- Procurement Act notices
def _pa_notice(ctx: Context, head: dict) -> dict:
    doc = ctx.doc
    scope = doc.index_of("Scope", start=doc.index_of("Report concerns about this procurement"))
    get = lambda label, start=scope: clean_value(doc.after(label, start=max(start, 0)))

    cpvs = _cpvs_in(doc.tokens[max(scope, 0):])
    category = get("Main procurement category")
    procedure = get("Procedure type")
    description = get("Description")

    fields: dict = {
        "related_tender_id": get("Reference"),
        "local_description": description,
        "notice_summary_english": description,
        "contract_type_actual": category,
        "notice_contract_type": ctx.lookup("contract_type_map", category),
        "type_of_procedure_actual": procedure,
        "type_of_procedure": ctx.lookup("procedure_map", procedure, "Other"),
    }

    # deadline (tender notices)
    deadline = get("Tender submission deadline") or get("Submission deadline")
    if deadline:
        fields["notice_deadline"] = _published(deadline) or to_datetime_str(deadline)

    # value: "Total value (estimated)" on tender notices, sum of contract values on awards
    total_label = doc.index_of("Total value (estimated)")
    values = []
    if total_label >= 0:
        m = _MONEY_EXCL.search(doc.tokens[total_label + 1])
        values = [parse_amount(m.group(1))] if m else []

    # contracts / suppliers (award notices)
    lots, contract_starts = [], [i for i, t in enumerate(doc.tokens) if re.match(r"^Contract \d+(\.|$)", t)]
    seen_contract = set()
    for start in contract_starts:
        label = doc.tokens[start]
        if label in seen_contract:
            continue
        nxt = doc.tokens[start + 1] if start + 1 < len(doc.tokens) else ""
        if nxt not in ("Supplier", "Suppliers", "Lots") and not nxt.startswith("Supplier"):
            continue
        seen_contract.add(label)
        end = next((j for j in contract_starts if j > start and doc.tokens[j] != label), len(doc.tokens))
        block = doc.tokens[start:end]
        supplier = block[block.index("Supplier") + 1] if "Supplier" in block[:-1] else None
        excl = next((m for t in block if (m := _MONEY_EXCL.search(t))), None)
        incl = next((m for t in block if (m := _MONEY_INCL.search(t))), None)
        signed = next((block[k + 1] for k, t in enumerate(block[:-1]) if t in ("Date signed", "Award decision date")), None)
        period = next((m for t in block if (m := _PERIOD.match(t))), None)
        lot_title = re.sub(r"^Contract \d+\.?\s*", "", label).strip() or head["title"]
        net = parse_amount(excl.group(1)) if excl else 0.0
        if net:
            values.append(net)
        lot_cpv = _cpvs_in(block)
        lots.append(lot(
            lot_number=len(lots) + 1,
            lot_title=lot_title, lot_title_english=lot_title,
            contract_start_date=to_datetime_str(period.group(1)) if period else None,
            contract_end_date=to_datetime_str(period.group(2)) if period else None,
            lot_cpvs=lot_cpv_list(c for c, _ in (lot_cpv or cpvs)),
            award_details=[award(
                bidder_name=supplier,
                award_date=to_date_str(signed),
                netawardvaluelc=float(net or 0.0),
                grossawardvaluelc=float(parse_amount(incl.group(1)) or 0.0) if incl else 0.0,
            )] if supplier else [],
        ))
    if lots:
        fields["lot_details"] = lots
    elif ctx.raw.kind == "spn":
        lot_titles = [t for t in doc.tokens[: max(scope, 0)] if re.match(r"^Lot \w+\.", t)]
        lots = [lot(lot_number=n, lot_title=re.sub(r"^Lot \w+\.\s*", "", t), lot_title_english=re.sub(r"^Lot \w+\.\s*", "", t),
                    lot_actual_number=re.match(r"^Lot (\w+)\.", t).group(1), lot_cpvs=lot_cpv_list(c for c, _ in cpvs))
                for n, t in enumerate(lot_titles, start=1)]
        if lots:
            fields["lot_details"] = lots
    if values and total_label >= 0:
        fields["est_amount"] = fields["netbudgetlc"] = float(values[0])

    # buyer
    authority = doc.index_of("Contracting authority", start=max(scope, 0))
    authority = doc.index_of("Contracting authority", start=authority + 1) if authority >= 0 else -1
    block = doc.between("Contracting authority", ("Back to top", "Other organisation", "Contact organisation"),
                        start=max(authority - 1, 0)) if authority >= 0 else []
    block = [t for t in block if not t.startswith("Public Procurement Organisation Number")]
    while block and block[0] in ("Contracting authority", "Contracting authorities"):
        block = block[1:]
    org = _org_block(block)
    fields["customer_details"] = [ctx.customer(
        org_name=org.get("org_name") or head["buyer"], org_email=org.get("org_email"),
        org_website=org.get("org_website"), org_address=org.get("org_address"), org_city=org.get("org_city"),
        postal_code=org.get("postal_code"), contact_person=org.get("contact_person"),
        customer_nuts=org.get("customer_nuts"), org_phone=org.get("org_phone"),
        type_of_authority_code=org.get("type_of_authority_code"))]
    fields["_cpvs"] = cpvs
    return fields


# ---------------------------------------------------------------- EU-style forms (F01..F25)
def _section(doc: CleanDoc, code: str, start: int = 0) -> int:
    return doc.index_of(code, start=start, prefix=True)


def _f_notice(ctx: Context, head: dict) -> dict:
    doc = ctx.doc
    after = lambda code, start=0: clean_value(doc.after(code, start=start, prefix=True))

    org_start = _section(doc, "I.1) Name and addresses")
    org_tokens = doc.between(doc.tokens[org_start], ("one.2)", "I.2)", "one.3)", "one.4)", "I.4)", "one.5)",
                                                       "I.5)", "one.6)", "I.6)", "Section two: Object")) if org_start >= 0 else []
    org: dict = {"org_name": org_tokens[0] if org_tokens else head["buyer"]}
    address = []
    for i, t in enumerate(org_tokens[1:], start=1):
        nxt = org_tokens[i + 1] if i + 1 < len(org_tokens) else None
        if t in ("Email", "Contact", "Country", "Telephone", "Region code", "NUTS code", "Main address", "Companies House", "Fax"):
            key = {"Email": "org_email", "Contact": "contact_person", "Telephone": "org_phone", "Region code": "customer_nuts",
                   "NUTS code": "customer_nuts", "Main address": "org_website", "Fax": "org_fax"}.get(t)
            if key and nxt:
                org.setdefault(key, nxt)
            address = address if org.get("_done") else address
            org["_done"] = True
        elif not org.get("_done"):
            address.append(t)
    org.pop("_done", None)
    if address:
        org["org_address"] = " ".join(address)[:250]
        if _POSTCODE.match(address[-1]):
            org["postal_code"] = address[-1]
            if len(address) >= 2:
                org["org_city"] = address[-2]

    main_cpv = _cpvs_in([after("II.1.2) Main CPV code") or ""])
    extra_cpvs = _cpvs_in(doc.tokens[_section(doc, "II.2) Description"):]) if _section(doc, "II.2) Description") >= 0 else []
    category = after("II.1.3) Type of contract")
    description = after("II.1.4) Short description")
    procedure = after("IV.1.1) Type of procedure") or after("IV.1.1) Form of procedure")
    value_text = after("II.1.7) Total value of the procurement") or after("II.1.5) Estimated total value")
    value = parse_amount(value_text) if value_text else None
    if value is None:
        for code in ("II.1.7)", "II.1.5)"):
            idx = _section(doc, code)
            for nxt in doc.tokens[idx + 1: idx + 3] if idx >= 0 else []:
                if nxt.startswith("Value") and parse_amount(nxt) is not None:
                    value = parse_amount(nxt)
                    break
            if value is not None:
                break

    fields: dict = {
        "local_title": after("II.1.1) Title") or head["title"],
        "related_tender_id": clean_value(doc.after("Reference number", start=max(_section(doc, "II.1.1) Title"), 0))),
        "local_description": description,
        "notice_summary_english": description,
        "contract_type_actual": category,
        "notice_contract_type": ctx.lookup("contract_type_map", category),
        "type_of_procedure_actual": procedure,
        "type_of_procedure": ctx.lookup("procedure_map", procedure, "Other"),
        "customer_main_activity": None,
    }
    fields.pop("customer_main_activity")
    if value:
        fields["est_amount"] = fields["netbudgetlc"] = float(value)
    deadline = after("IV.2.2) Time limit for receipt of tenders or requests to participate")
    if deadline:
        fields["notice_deadline"] = to_datetime_str(deadline)

    # awards: "V.2.3) Name and address of the contractor" blocks
    awards = []
    for i, t in enumerate(doc.tokens):
        if t.startswith("V.2.3) Name and address of the contractor"):
            name = doc.tokens[i + 1] if i + 1 < len(doc.tokens) else None
            date = clean_value(doc.after("V.2.1) Date of conclusion of the contract", start=max(i - 40, 0), prefix=True))
            val = clean_value(doc.after("Total value of the contract/lot", start=i, prefix=True))
            if name:
                awards.append(award(bidder_name=name, award_date=to_date_str(date),
                                    netawardvaluelc=float(parse_amount(val) or 0.0) if val else 0.0))
    cpvs = main_cpv or extra_cpvs
    title = fields["local_title"]
    if title:
        fields["lot_details"] = [lot(lot_number=1, lot_title=title, lot_title_english=title,
                                     lot_description=after("II.2.4) Description of the procurement"),
                                     contract_type=fields["notice_contract_type"], lot_contract_type_actual=category,
                                     contract_number=fields["related_tender_id"],
                                     lot_cpvs=lot_cpv_list(c for c, _ in (extra_cpvs or cpvs)),
                                     award_details=awards)]
    fields["customer_details"] = [ctx.customer(
        org_name=org.get("org_name"), org_email=org.get("org_email"), org_website=org.get("org_website"),
        org_address=org.get("org_address"), org_city=org.get("org_city"), postal_code=org.get("postal_code"),
        contact_person=org.get("contact_person"), customer_nuts=org.get("customer_nuts"),
        org_phone=org.get("org_phone"), org_fax=org.get("org_fax"),
        customer_main_activity=after("I.5) Main activity") or after("I.6) Main activity"),
        type_of_authority_code=after("I.4) Type of the contracting authority"))]
    if org.get("org_website"):
        fields["additional_tender_url"] = _url(org["org_website"])
    fields["_cpvs"] = cpvs
    return fields


def _url(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    return value if re.match(r"^https?://", value, re.I) else "http://" + value


def _dashes(text: str | None) -> str | None:
    """The samples store titles with plain hyphens instead of en/em dashes."""
    return text.replace("–", "-").replace("—", "-") if text else text


@register("gb_findtenserv")
def extract(ctx: Context) -> dict:
    head = _header(ctx.doc)
    is_form = bool(head["notice_type_text"] and head["notice_type_text"].startswith("F"))
    fields = _f_notice(ctx, head) if is_form else _pa_notice(ctx, head)
    cpvs = fields.pop("_cpvs", [])
    fields["local_title"] = _dashes(fields.get("local_title") or head["title"])
    for item in fields.get("lot_details") or []:
        item["lot_title"], item["lot_title_english"] = _dashes(item["lot_title"]), _dashes(item["lot_title_english"])
    for customer in fields.get("customer_details") or []:
        customer["org_website"] = _url(customer.get("org_website"))
    fields.update({
        "notice_no": head["notice_no"],
        "publish_date": _published(head["published"]),
        "document_type_description": "Tender notice" if ctx.raw.kind == "spn" else head["notice_type_text"],
        "cpvs": cpv_list(c for c, _ in cpvs),
        "cpv_at_source": ",".join(c for c, _ in cpvs) or None,
        "class_codes_at_source": ",".join(c for c, _ in cpvs) or None,
        "class_title_at_source": ",".join(t for _, t in cpvs)[:1000] or None,
        "category": ",".join(t for _, t in cpvs) or None,
    })
    if not fields["cpvs"]:
        from .base import REVIEW
        ctx.flag("cpvs", "no_cpv_on_page", REVIEW)
    return fields
