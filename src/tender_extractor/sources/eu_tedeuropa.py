"""TED (eForms) rule extractor.

The viewer page has a short "Summary" box followed by the full notice in numbered
sections, each a list of ``Label | : | value`` cells:

    1.1. Buyer | 2.1. Procedure | 2.1.1. Purpose (CPV) | 2.1.3. Value | 5.1. Lot (one per lot)
    6. Results | 8.1. ORG-000n (organisations with their roles) | Notice information

Only the full notice is read (the summary repeats the same values).
"""
from __future__ import annotations

import re

from ..extractors.dates import to_date_str, to_datetime_str
from ..extractors.money import parse_amount
from ..postprocess.defaults import award, lot
from .base import REVIEW, Context, clean_value, cpv_list, lot_cpv_list, register

_CPV = re.compile(r"^\d{8}$")
_NOTICE_NO = re.compile(r"^(\d{8}-\d{4})\b")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class Sections:
    def __init__(self, tokens: list[str]):
        self.t = tokens
        self.marks: list[tuple[int, str, str]] = []
        for i in range(len(tokens) - 1):
            if re.fullmatch(r"\d+(\.\d+)*\.", tokens[i]):
                self.marks.append((i, tokens[i], tokens[i + 1]))

    def find(self, number: str, name: str | None = None) -> list[tuple[int, int]]:
        """(start, end) of every section with this number (and heading)."""
        out = []
        for k, (i, num, head) in enumerate(self.marks):
            if num == number and (name is None or head == name):
                depth = num.count(".")
                end = next((j for j, n, _ in self.marks[k + 1:] if n.count(".") <= depth), len(self.t))
                out.append((i, end))
        return out

    def value(self, label: str, span: tuple[int, int] | None, nth: int = 0) -> str | None:
        if not span:
            return None
        start, end = span
        hits = 0
        for i in range(start, end - 2):
            if self.t[i] == label and self.t[i + 1] in (":", "):"):
                if hits == nth:
                    return clean_value(self.t[i + 2])
                hits += 1
        return None

    def values_after(self, label: str, span, count: int) -> list[str]:
        start, end = span
        for i in range(start, end - 1):
            if self.t[i] == label and self.t[i + 1] in (":", "):"):
                return self.t[i + 2: i + 2 + count]
        return []

    def cpvs(self, span) -> list[str]:
        if not span:
            return []
        return [t for t in self.t[span[0]:span[1]] if _CPV.match(t)]

    def nuts(self, span) -> str | None:
        if not span:
            return None
        for i in range(span[0], span[1] - 1):
            if self.t[i] == "(" and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{0,3}", self.t[i + 1]):
                return self.t[i + 1]
        return None


def _money(sec: Sections, label: str, span) -> tuple[float | None, str | None]:
    parts = sec.values_after(label, span, 2) if span else []
    if not parts:
        return None, None
    currency = parts[1] if len(parts) > 1 and _CURRENCY.match(parts[1]) else None
    return parse_amount(parts[0], decimal_comma=True), currency


def _duration(sec: Sections, span) -> str | None:
    for label in ("Duration", "Other duration"):
        parts = sec.values_after(label, span, 2) if span else []
        if parts and parts[0].isdigit():
            unit = parts[1].upper().rstrip("S") if len(parts) > 1 else ""
            return f"{parts[0]} {unit}".strip()
    return None


@register("eu_tedeuropa")
def extract(ctx: Context) -> dict:
    doc = ctx.doc
    tokens = doc.tokens
    full = next((i for i in range(len(tokens) - 1) if tokens[i] == "1." and tokens[i + 1] == "Buyer"), 0)
    sec = Sections(tokens[full:])
    one = lambda num, name=None: (sec.find(num, name) or [None])[0]

    procedure, purpose = one("2.1.", "Procedure"), one("2.1.1.", "Purpose")
    place, value_span = one("2.1.2.", "Place of performance"), one("2.1.3.", "Value")
    info = (full + 0, len(tokens))
    info_span = (next((i for i in range(len(sec.t)) if sec.t[i] == "Notice information"), 0), len(sec.t))

    notice_no = next((m.group(1) for t in tokens[:60] if (m := _NOTICE_NO.match(t))), None)
    nature = sec.value("Main nature of the contract", purpose or procedure)
    proc_text = sec.value("Type of procedure", procedure)
    description = sec.value("Description", procedure)
    language_name = sec.value("Languages in which this notice is officially available", info_span)
    language = ctx.lookup("languages", (language_name or "").split(",")[0].strip())
    cpvs = sec.cpvs(purpose)
    amount, currency = _money(sec, "Estimated value excluding VAT", value_span)
    if amount is None and ctx.raw.kind == "ca":
        result_span = one("6.", "Results") or info_span
        amount, currency = _money(sec, "Value of all contracts awarded in this notice", (0, len(sec.t)))
    form_type = sec.value("Form type", info_span)
    place_country = ctx.lookup("countries", sec.value("Country", place))

    # buyer organisation (role "Buyer")
    customer = None
    for start, end in sec.find("8.1."):
        roles = sec.value("Roles of this organisation", (start, end)) or ""
        if "Buyer" in roles or customer is None:
            org = (start, end)
            country = ctx.lookup("countries", sec.value("Country", org))
            customer = ctx.customer(
                org_name=sec.value("Official name", org),
                org_address=sec.value("Postal address", org),
                org_city=sec.value("Town", org),
                postal_code=sec.value("Postcode", org),
                customer_nuts=sec.nuts(org),
                org_country=country,
                org_email=sec.value("Email", org),
                org_phone=sec.value("Telephone", org),
                org_fax=sec.value("Fax", org),
                contact_person=sec.value("Contact point", org),
                org_website=sec.value("Internet address", org),
                org_language=language,
                customer_main_activity=ctx.lookup("activity_codes", sec.value("Activity of the contracting authority", one("1.1.", "Buyer")))
                or ctx.lookup("activity_codes", sec.value("Activity of the contracting entity", one("1.1.", "Buyer"))),
                type_of_authority_code=ctx.lookup("authority_codes", sec.value("Legal type of the buyer", one("1.1.", "Buyer"))),
            )
            if "Buyer" in roles:
                break

    # lots
    winners: dict[str, dict] = {}
    for start, end in sec.find("6.1."):
        span = (start, end)
        lot_id = sec.value("Identifier of lot or group of lots", span) or (sec.t[start + 3] if start + 3 < end else "")
        name = sec.value("Winner", span) or sec.value("Official name", span)
        value, _ = _money(sec, "Value of the tender", span)
        if name:
            winners.setdefault(lot_id, award(bidder_name=name, netawardvaluelc=float(value or 0.0),
                                             award_date=to_date_str(sec.value("Date of the conclusion of the contract", span))))
    lots = []
    for start, end in sec.find("5.1.", "Lot"):
        span = (start, end)
        lot_id = sec.t[start + 3] if start + 3 < end and sec.t[start + 2] == ":" else None
        title = sec.value("Title", span)
        if not title:
            continue
        lot_purpose = next(((s, e) for s, e in sec.find("5.1.1.", "Purpose") if start <= s < end), span)
        lot_nature = sec.value("Main nature of the contract", lot_purpose)
        lot_cpvs = sec.cpvs(lot_purpose)
        lot_value, _ = _money(sec, "Estimated value excluding VAT", span)
        criteria = []
        crit_span = next(((s, e) for s, e in sec.find("5.1.10.", "Award criteria") if start <= s < end), None)
        if crit_span:
            for i in range(crit_span[0], crit_span[1] - 2):
                if sec.t[i] == "Type" and sec.t[i + 1] == ":":
                    kind = sec.t[i + 2].lower()
                    weight = next((parse_amount(sec.t[j + 2], decimal_comma=True) for j in range(i, min(i + 30, crit_span[1] - 2))
                                   if sec.t[j] == "Award criterion number" and sec.t[j + 1] == ":"), None)
                    criteria.append({"lot_criteria_title": kind, "lot_criteria_weight": weight,
                                     "lot_is_price_related": kind in ("price", "cost")})
        english = (language or "EN") == "EN"
        lot_description = sec.value("Description", span)
        start_date = sec.value("Start date", span)
        lots.append(lot(
            lot_number=len(lots) + 1,
            lot_actual_number=lot_id,
            lot_title=title[:4000],
            lot_title_english=title[:4000] if english else None,
            lot_description=lot_description,
            lot_description_english=lot_description if english else None,
            lot_contract_type_actual=lot_nature.lower() if lot_nature else None,
            contract_type=ctx.lookup("contract_type_map", lot_nature),
            lot_cpv_at_source=",".join(lot_cpvs[:1]) or None,
            lot_cpvs=lot_cpv_list(lot_cpvs[:1] or cpvs[:1]),
            lot_nuts=sec.nuts(next(((s, e) for s, e in sec.find("5.1.2.", "Place of performance") if start <= s < end), None)),
            contract_duration=_duration(sec, span),
            contract_start_date=to_datetime_str(start_date),
            lot_netbudget=float(lot_value or 0.0) if currency == "EUR" else 0.0,
            lot_netbudget_lc=float(lot_value or 0.0),
            lot_criteria=criteria,
            award_details=[winners[lot_id]] if lot_id in winners else [],
        ))

    deadline_parts = sec.values_after("Deadline for receipt of tenders", (0, len(sec.t)), 3)
    deadline = None
    if deadline_parts:
        time_part = next((m.group(0) for part in deadline_parts[1:] if (m := re.match(r"\d{2}:\d{2}(:\d{2})?", part))), "00:00:00")
        deadline = to_datetime_str(f"{deadline_parts[0]} {time_part}")

    english = (language or "EN") == "EN"
    fields: dict = {
        "notice_no": notice_no,
        "local_title": sec.value("Title", procedure),
        "local_description": description,
        "notice_summary_english": description if english else None,
        "main_language": language,
        "document_type_description": ctx.lookup("form_type_codes", form_type, (form_type or "").lower() or None),
        "related_tender_id": sec.value("OJ S issue number", info_span),
        "publish_date": to_datetime_str(sec.value("Publication date", info_span)),
        "dispatch_date": to_datetime_str(sec.value("Notice dispatch date", info_span)),
        "notice_deadline": deadline,
        "document_opening_time": to_date_str(sec.value("Opening date", (0, len(sec.t)))),
        "contract_type_actual": nature.lower() if nature else None,
        "notice_contract_type": ctx.lookup("contract_type_map", nature),
        "type_of_procedure_actual": ctx.lookup("procedure_codes", proc_text, proc_text.lower() if proc_text else None),
        "type_of_procedure": ctx.lookup("procedure_map", proc_text, "Other"),
        "cpvs": cpv_list(cpvs),
        "cpv_at_source": ",".join(dict.fromkeys(cpvs)) or None,
        "currency": currency or "EUR",
        "contract_duration": lots[0]["contract_duration"] if lots else None,
        "lot_details": lots,
    }
    if amount:
        fields["est_amount"] = fields["netbudgetlc"] = float(amount)
        if (currency or "EUR") == "EUR":
            fields["netbudgeteuro"] = float(amount)
    country = place_country or (customer or {}).get("org_country")
    if country:
        fields["performance_country"] = [{"performance_country": country}]
    if customer:
        fields["customer_details"] = [customer]
    if not language:
        ctx.flag("main_language", "language_not_found", REVIEW, language_name or "")
    return fields
