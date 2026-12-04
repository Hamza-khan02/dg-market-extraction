"""NIC "BOQ" workbook (the price schedule inside a Mahatenders tender ZIP).

The layout follows the standard NIC template shown in the client documentation
(``in_mahatenders_spn.pdf``): a few heading rows ("Tender Inviting Authority",
"Name of Work", "Contract No"), then a table

    Sl. No. | Item Description | Quantity | Units | Estimated Rate | TOTAL AMOUNT ... | ... In Words

followed by item rows and a "Total in Figures" row. Columns are located by keyword,
not by position, so merged cells, extra columns and both ``.xls`` and ``.xlsx`` work.
"""
from __future__ import annotations

import io
import re

from ..extractors.money import parse_amount

_HEADER_KEYS = {
    "sno": re.compile(r"^(sl|s|sr)\.?\s*no", re.I),
    "description": re.compile(r"item\s*description|description of (item|work)|particulars", re.I),
    "quantity": re.compile(r"^(quantity|qty)", re.I),
    "unit": re.compile(r"^units?$|^uom$", re.I),
    "rate": re.compile(r"estimated\s*rate|^rate", re.I),
    "amount": re.compile(r"total\s*amount|^amount", re.I),
}
_META = {
    "name_of_work": re.compile(r"^name of (the )?work\s*:?\s*(.*)$", re.I | re.S),
    "authority": re.compile(r"^tender inviting authority\s*:?\s*(.*)$", re.I | re.S),
    "contract_no": re.compile(r"^contract no\s*:?\s*(.*)$", re.I | re.S),
}
_TOTAL = re.compile(r"total in figures|grand total|^total$", re.I)


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return re.sub(r"\s+", " ", str(value)).strip()


def _number(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return parse_amount(value) if isinstance(value, str) and re.fullmatch(r"[\s\d.,]+", value or "") and value.strip() else None


def load_sheets(content: bytes, filename: str = "") -> list[tuple[str, list[list]]]:
    """Every sheet as ``(name, rows)``; cell values are the cached results of formulas."""
    if content[:2] == b"PK" or filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        return [(ws.title, [list(row) for row in ws.iter_rows(values_only=True)]) for ws in book.worksheets]
    import xlrd
    book = xlrd.open_workbook(file_contents=content)
    return [(sheet.name, [sheet.row_values(r) for r in range(sheet.nrows)]) for sheet in book.sheets()]


def _find_header(rows: list[list]) -> tuple[int, dict[str, int]] | None:
    for index, row in enumerate(rows[:80]):
        cols: dict[str, int] = {}
        for col, value in enumerate(row):
            text = _text(value)
            if not text or "in words" in text.lower():
                continue
            for key, pattern in _HEADER_KEYS.items():
                if key not in cols and pattern.search(text):
                    cols[key] = col
                    break
        if "description" in cols and ("quantity" in cols or "amount" in cols):
            return index, cols
    return None


def parse_sheet(name: str, rows: list[list]) -> dict | None:
    found = _find_header(rows)
    if not found:
        return None
    header_row, cols = found
    meta: dict[str, str] = {}
    for row in rows[:header_row]:
        for value in row:
            text = _text(value)
            for key, pattern in _META.items():
                m = pattern.match(text)
                if m and key not in meta and m.groups()[-1].strip():
                    meta[key] = m.groups()[-1].strip()

    def cell(row, key):
        col = cols.get(key)
        return row[col] if col is not None and col < len(row) else None

    items, total = [], None
    for row in rows[header_row + 1:]:
        texts = [_text(v) for v in row]
        if not any(texts):
            continue
        if any(_TOTAL.search(t) for t in texts):
            numbers = [n for n in (_number(v) for v in row) if n is not None]
            if numbers:
                total = numbers[-1]
            continue
        description = _text(cell(row, "description"))
        if not description or re.fullmatch(r"\d{1,2}", description):
            continue                                   # blank line or the "1 2 3 4 5" column-number row
        quantity, amount = _number(cell(row, "quantity")), _number(cell(row, "amount"))
        rate = _number(cell(row, "rate"))
        if quantity is None and amount is None and rate is None:
            continue                                   # section heading without figures
        items.append({
            "sno": _text(cell(row, "sno")), "description": description, "quantity": quantity,
            "unit": _text(cell(row, "unit")), "rate": rate,
            "amount": amount if amount is not None else (quantity * rate if quantity and rate else None),
        })
    if not items:
        return None
    if total is None:
        amounts = [i["amount"] for i in items if i["amount"]]
        total = round(sum(amounts), 2) if amounts else None
    return {"sheet": name, "meta": meta, "items": items, "total": total}


def parse_boq(content: bytes, filename: str = "") -> dict:
    """Parse a BOQ workbook. ``status`` is ``ok`` or ``no_boq_table``."""
    sheets = [parsed for name, rows in load_sheets(content, filename) if (parsed := parse_sheet(name, rows))]
    if not sheets:
        return {"status": "no_boq_table", "filename": filename, "sheets": [], "items": [], "total": None, "meta": {}}
    items = [item for sheet in sheets for item in sheet["items"]]
    totals = [s["total"] for s in sheets if s["total"]]
    return {"status": "ok", "filename": filename, "sheets": sheets, "items": items,
            "total": round(sum(totals), 2) if totals else None, "meta": sheets[0]["meta"]}


def boq_text(boq: dict) -> str:
    """Plain-text rendering appended to ``notice_text`` (documentation: "all data in notice_text")."""
    lines = [f"BOQ: {boq.get('filename', '')}"]
    for key, value in (boq.get("meta") or {}).items():
        lines.append(f"{key.replace('_', ' ').title()}: {value}")
    lines.append("Sl. No. | Item Description | Quantity | Units | Estimated Rate | Total Amount")
    for item in boq.get("items", []):
        lines.append(" | ".join(_text(item.get(k)) for k in ("sno", "description", "quantity", "unit", "rate", "amount")))
    if boq.get("total") is not None:
        lines.append(f"Total in Figures | {_text(boq['total'])}")
    return "\n".join(lines)
