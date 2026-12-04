"""Marchés Online rule extractor.

The notice body is mostly one long text block ("Label : value Label : value ..."), so
fields are read with regular expressions on the cleaned text. Labels come from the
French BOAMP/JOUE notice models (Section 1 - Identification de l'acheteur, ...).
"""
from __future__ import annotations

import re

from ..extractors.dates import to_date_str, to_datetime_str
from ..extractors.money import parse_amount
from ..postprocess.defaults import award, lot
from .base import REVIEW, Context, clean_value, cpv_list, lot_cpv_list, register

# labels that end a value (the next "Label :" in the running text)
_NEXT = (r"(?=\s+(?:Section \d|Type de|N° National|Ville|Code postal|Groupement|Département|Lien vers|Identifiant|"
         r"Intégralité|Utilisation|Nom du contact|Adresse mail|Numéro de téléphone|Type de procédure|Conditions de|"
         r"Technique d'achat|Date et heure|Présentation des|Réduction du|Possibilité|L'acheteur|Intitulé du|"
         r"Code CPV|Type de marché|Description succincte|Lieu principal|Durée du|La consultation|Marché alloti|"
         r"Valeur estimée|Estimation de la valeur|Critères|Visite|Autres informations|Description du lot|"
         r"Code\(s\) CPV|Lieu d'exécution|Mots descripteurs|Objet du marché|Attributaire|Titulaire|Montant|"
         r"Attribution du marché|Date d'attribution|Nature du marché|Classification CPV|Critères d'attribution|"
         r"Référence acheteur|Nombre d'offres|Marché n°|Instance chargée|Renseignements complémentaires|"
         r"Envoi le|Recevoir des avis)\b|$)")
_PROCEDURES = ("Procédure adaptée", "Appel d'offres ouvert", "Appel d'offres restreint", "Procédure négociée",
               "Dialogue compétitif", "Concours", "Procédure avec négociation", "Marché négocié", "Autre procédure")


def _field(text: str, label: str) -> str | None:
    m = re.search(re.escape(label) + r"\s*:\s*(.+?)" + _NEXT, text, re.S | re.I)
    return clean_value(m.group(1).strip(" .;")) if m else None


def _contract_type(ctx: Context, *texts: str | None) -> str | None:
    for text in texts:
        low = (text or "").lower()
        for keyword, value in ctx.profile.get("contract_type_keywords") or []:
            if keyword in low:
                return value
    return None


def _cpvs(text: str) -> list[str]:
    codes: list[str] = []
    for m in re.finditer(r"CPV", text, re.I):
        for code in re.findall(r"(?<!\d)(\d{8})(?:-\d)?(?!\d)", text[m.end(): m.end() + 160]):
            if code not in codes:
                codes.append(code)
    return codes


@register("fr_marcheson")
def extract(ctx: Context) -> dict:
    doc = ctx.doc
    text = " ".join(doc.tokens)

    head = re.search(r"Nouvelle recherche\s+(.+?)\s+Retour à la liste\s+(.+?)\s+\1\s+(\d{2,3}[AB]?\s*-\s*.+?)\s+Mise en ligne\s*:\s*(\d{2}/\d{2}/\d{4})",
                     text, re.S)
    title = head.group(1).strip() if head else (doc.tokens[1] if len(doc.tokens) > 1 else None)
    buyer = head.group(2).strip() if head else (doc.tokens[0] if doc.tokens else None)
    place = head.group(3).strip() if head else None
    published = head.group(4) if head else None

    after_head = text[head.end():head.end() + 400] if head else ""
    category = None
    m = re.match(r"\s*(?:Limite de réponse\s*:\s*\d{2}/\d{2}/\d{4}\s*)?(.+?)\s*(?:" + "|".join(map(re.escape, _PROCEDURES))
                 + r"|Accéder à tous|Avis n°|DCE en ligne|$)", after_head, re.S)
    if m:
        category = clean_value(m.group(1).strip(" |"))
    # the procedure label of the page header ("Procédure adaptée", "Appel d'offres ouvert", ...) is what
    # the samples store; the notice body's own wording is the fallback
    procedure_text = next((p for p in _PROCEDURES if p in after_head), None) or _field(text, "Type de procédure")

    if ctx.raw.kind == "ca":
        url_no = re.search(r"/a[mo]-(\d+-\d+)/?$", ctx.raw.notice_url or "")
        notice_no = url_no.group(1) if url_no else None
    else:
        avis = re.search(r"Avis n°\s*([A-Z]{2}-\d{4}-\d+)", text)
        notice_no = avis.group(1) if avis else None

    deadline = None
    m = re.search(r"Date et heure limite de réception des (?:plis|offres)[^:]*:\s*(\d{2}/\d{2}/\d{4})(?:\s*à\s*(\d{1,2})[:h](\d{2}))?", text)
    if m:
        deadline = to_datetime_str(f"{m.group(1)} {m.group(2)}:{m.group(3)}" if m.group(2) else m.group(1))
    else:
        m = re.search(r"Limite de réponse\s*:\s*(\d{2}/\d{2}/\d{4})", text)
        deadline = to_datetime_str(m.group(1)) if m else None

    description = (_field(text, "Description succincte du marché") or _field(text, "Objet du marché")
                   or _field(text, "Description"))
    market_type = _field(text, "Type de marché") or _field(text, "Nature du marché")
    cpvs = _cpvs(text)
    duration = re.search(r"Durée du marché \(en (mois|jours|années)\)\s*:\s*(\d+)", text)
    value = None
    m = re.search(r"(?:Valeur estimée|Estimation de la valeur)[^:]*du marché[^:]*:\s*([\d\s.,]+)\s*(?:euros|€)", text)
    if m:
        value = parse_amount(m.group(1), decimal_comma=True)

    # lots: "Description du lot : <title>. Code(s) CPV ... : <cpv> Estimation ... : <value> euros"
    lots = []
    for m in re.finditer(r"Description du lot\s*:\s*(.+?)(?=\s+-\s+Description du lot|\s+Section 6|$)", text, re.S):
        block = m.group(1)
        lot_title = re.split(r"\s+Code\(s\) CPV|\s+Estimation de la valeur|\s+Lieu d'exécution", block)[0].strip(" .")
        lot_cpvs = _cpvs(block)
        val = re.search(r"Estimation de la valeur hors taxes du lot\s*:\s*([\d\s.,]+)", block)
        lot_value = parse_amount(val.group(1), decimal_comma=True) if val else None
        if lot_title:
            lots.append(lot(lot_number=len(lots) + 1, lot_title=lot_title[:4000], lot_description=lot_title,
                            lot_cpvs=lot_cpv_list(lot_cpvs or cpvs[:1]),
                            lot_netbudget_lc=float(lot_value or 0.0), lot_netbudget=float(lot_value or 0.0)))

    # award notices: winner name(s)
    winners = re.findall(r"(?:Nom du titulaire|Nom officiel du titulaire|Attributaire|Titulaire du marché|Titulaire)"
                         r"\s*:\s*(.+?)" + _NEXT, text)
    winners = [re.split(r",|\s\d{2}\s?\d{3}\s", w)[0].strip() for w in winners]
    if not winners:     # "Marché n° : X  <winner>, <address>  Montant HT"
        m = re.search(r"Marché n°\s*:\s*\S+\s+(.+?),", text)
        winners = [m.group(1).strip()] if m else []
    award_date = _field(text, "Date d'attribution")
    if ctx.raw.kind == "ca" and winners:
        amounts = re.findall(r"Montant[^:]{0,60}:\s*([\d\s.,]+)\s*(?:euros|€)", text, re.I)
        awards = [award(bidder_name=w.strip(" .")[:2000], award_date=to_date_str(award_date),
                        netawardvaluelc=float(parse_amount(amounts[i], decimal_comma=True) or 0.0) if i < len(amounts) else 0.0)
                  for i, w in enumerate(dict.fromkeys(winners))]
        if lots:
            lots[0]["award_details"] = awards
        elif title:
            lots = [lot(lot_number=1, lot_title=title, lot_cpvs=lot_cpv_list(cpvs[:1]), award_details=awards)]

    city = _field(text, "Ville")
    fields: dict = {
        "notice_no": notice_no,
        "local_title": title,
        "local_description": description,
        "contract_type_actual": category,
        "notice_contract_type": _contract_type(ctx, market_type, category, title),
        "type_of_procedure_actual": procedure_text,
        "type_of_procedure": ctx.lookup("procedure_map", procedure_text, "Other"),
        "publish_date": to_datetime_str(published),
        "notice_deadline": deadline,
        "related_tender_id": _field(text, "Identifiant interne de la consultation") or _field(text, "Référence acheteur"),
        "contract_duration": f"{duration.group(2)} {'MONTH' if duration.group(1) == 'mois' else 'DAY' if duration.group(1) == 'jours' else 'YEAR'}" if duration else None,
        "cpvs": cpv_list(cpvs),
        "cpv_at_source": ",".join(cpvs) or None,
        "class_codes_at_source": ",".join(cpvs) or None,
        "lot_details": lots,
        "customer_details": [ctx.customer(
            org_name=buyer or _field(text, "Nom complet de l'acheteur"),
            org_address=place,
            org_city=city.lower() if city else None,
            postal_code=_field(text, "Code postal"),
            contact_person=(_field(text, "Nom du contact") or "").lower() or None,
            org_phone=_field(text, "Numéro de téléphone du contact"),
            org_website=_field(text, "Adresse internet") or _field(text, "Lien vers le profil d'acheteur"),
        )],
    }
    if value:
        fields["est_amount"] = fields["netbudgetlc"] = fields["netbudgeteuro"] = float(value)
    if not cpvs:
        # The client maps the Marchés Online category to CPV ("CPVs: Mapped" in the documentation).
        # That table was not supplied, so a provisional keyword table is used and the record goes to review.
        low = " ".join(x for x in (category, title, description) if x).lower()
        codes = next((c for keyword, c in ctx.profile.get("cpv_keywords") or [] if keyword in low), None)
        codes = codes or (ctx.profile.get("cpv_default") or {}).get(fields["notice_contract_type"] or "Service") or []
        fields["cpvs"] = cpv_list(codes)
        fields["class_at_source"] = "OTHERS"
        ctx.flag("cpvs", "cpv_needs_classification", REVIEW, "no CPV code on the page; provisional mapping used")
        for item in fields["lot_details"]:
            item["lot_cpvs"] = item["lot_cpvs"] or lot_cpv_list(codes)
    return fields
