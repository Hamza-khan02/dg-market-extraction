"""IREPS "NIT" tender document (``viewNitPdf_*.pdf``).

Two layouts exist (client documentation ``in_ireps.pdf``):

* format 1, supply tenders: section "2. ITEM DETAILS" (items with description,
  consignee, quantity, estimated rate) and a delivery-period table
* format 2, works tenders: section "2. SCHEDULE" (schedules with amounts) and an
  "Advertised Value" in the header

The PDFs are generated from HTML and are text-based, so no OCR is involved. A PDF
without a text layer is reported as ``scanned`` and left for review.

Tables are read cell by cell (reading the page as flowing text mixes the columns:
"TemplateCondition ConfirmationRemarksDocuments"). Wrapped lines inside a cell are
rejoined by ``linebreaks.join_lines``, because wide cells wrap even inside a word.
Headings, tables and other lines are put in reading order to find which numbered
section ("4. ELIGIBILITY CONDITIONS") each table belongs to.
"""
from __future__ import annotations

import re
from pathlib import Path

import pdfplumber
from pdfplumber.utils.text import chars_to_textmap

from ..extractors.money import parse_amount
from .linebreaks import document_vocabulary, join_lines, join_texts

_FOOTER = re.compile(r"^Page \d+ of \d+\b")
_SECTION = re.compile(r"^(\d{1,2})\.\s+([A-Z][A-Z &/]{2,})\s*$")
MIN_CHARS_PER_PAGE = 40


def _cell(value) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\n", " ")).strip()


# --- reading the pages --------------------------------------------------------------------

def _midpoint_in(obj: dict, bbox) -> bool:
    x0, top, x1, bottom = bbox
    return x0 <= (obj["x0"] + obj["x1"]) / 2 <= x1 and top <= (obj["top"] + obj["bottom"]) / 2 <= bottom


def _cell_lines(chars: list[dict], bbox) -> list[dict]:
    inside = [c for c in chars if _midpoint_in(c, bbox)]
    if not inside:
        return []
    return [line for line in chars_to_textmap(inside).extract_text_lines(strip=True, return_chars=False)
            if line["text"]]


def _read_blocks(pdf) -> list[tuple]:
    """The document in reading order: ``("line", text)`` and ``("table", rows)`` blocks.

    A table row is a list of cells; a cell is ``None`` (merged) or ``(lines, bbox)``.
    """
    first_page = pdf.pages[0].extract_text() or ""
    running_head = {line.strip() for line in first_page.splitlines()[:3] if line.strip()}
    blocks: list[tuple] = []
    for number, page in enumerate(pdf.pages):
        tables = page.find_tables()
        boxes = [table.bbox for table in tables]
        for table in tables:
            chars = [c for c in page.chars if _midpoint_in(c, table.bbox)]
            rows = [[None if bbox is None else (_cell_lines(chars, bbox), bbox) for bbox in row.cells]
                    for row in table.rows]
            blocks.append((number, table.bbox[1], "table", rows))
        for line in page.extract_text_lines(strip=True, return_chars=False):
            text = line["text"]
            if not text or _FOOTER.match(text) or (number > 0 and text in running_head):
                continue
            if any(_midpoint_in(line, box) for box in boxes):
                continue
            blocks.append((number, line["top"], "line", text))
    blocks.sort(key=lambda block: (block[0], block[1]))
    return [(kind, payload) for _, _, kind, payload in blocks]


def _vocabulary(blocks: list[tuple]):
    lines = []
    for kind, payload in blocks:
        if kind == "line":
            lines.append(payload)
            continue
        for row in payload:
            for cell in row:
                if cell:
                    lines.extend(line["text"] for line in cell[0])
    return document_vocabulary(lines)


def _table_text(rows: list[list], vocab) -> list[list[str]]:
    """Rows of cell strings, wrapped lines rejoined."""
    out = []
    for row in rows:
        cells = []
        for cell in row:
            if cell is None:
                cells.append("")
                continue
            lines, (x0, _, x1, _) = cell
            if not lines:
                cells.append("")
                continue
            padding = max(min(line["x0"] for line in lines) - x0, 0.0)
            cells.append(_cell(join_lines(lines, x1 - padding, vocab)))
        out.append(cells)
    return out


def _sections(blocks: list[tuple]) -> dict[str, list[tuple]]:
    """``{"ITEM DETAILS": [blocks...], "ELIGIBILITY CONDITIONS": [...]}`` (tables already as text)."""
    out: dict[str, list[tuple]] = {}
    current = ""
    for kind, payload in blocks:
        if kind == "line":
            heading = _SECTION.match(payload)
            if heading:
                current = heading.group(2).strip()
                out.setdefault(current, [])
                continue
        out.setdefault(current, []).append((kind, payload))
    return out


# --- the parts of the document ------------------------------------------------------------

def _header_pairs(tables: list[list[list]]) -> dict[str, str]:
    """Label/value pairs from the "1. NIT HEADER" grid (two pairs per row)."""
    pairs: dict[str, str] = {}
    for table in tables:
        for row in table:
            cells = [_cell(c) for c in row]
            if len(cells) not in (2, 4):
                continue
            for i in range(0, len(cells) - 1, 2):
                label, value = cells[i], cells[i + 1]
                if label and value and len(label) <= 45 and label not in pairs:
                    pairs[label] = value
    return pairs


def _items(tables: list[list[list]]) -> list[dict]:
    """Format 1: rows of the ITEM DETAILS table."""
    items: list[dict] = []
    for table in tables:
        cols: dict[str, int] | None = None
        for row in table:
            cells = [_cell(c) for c in row]
            joined = " ".join(cells)
            if cells and cells[0].startswith("S.No") and "PL Code" in joined:
                cols = {name: i for i, name in enumerate(cells)}
                continue
            if cols is None:
                continue
            filled = [c for c in cells if c]
            if not filled:
                continue
            if re.fullmatch(r"\d{1,3}", cells[0]):
                rate_col = next((i for name, i in cols.items() if name.startswith("Estimated")), len(cells) - 1)
                cur_col = next((i for name, i in cols.items() if name.startswith("Currency")), None)
                type_col = next((i for name, i in cols.items() if name.startswith("Item Type")), 2)
                items.append({
                    "sno": int(cells[0]), "pl_code": cells[1] if len(cells) > 1 else "",
                    "item_type": cells[type_col] if type_col < len(cells) else "",
                    "currency": cells[cur_col] if cur_col is not None and cur_col < len(cells) else "",
                    "estimated_rate": parse_amount(cells[rate_col]) if rate_col < len(cells) else None,
                    "description": "", "consignee": "", "state": "", "quantity": None, "unit": "",
                    "item_ref": "",
                })
            elif items and filled[0].startswith("Description"):
                items[-1]["description"] = re.sub(r"^Description\s*:-?\s*", "", filled[0]).strip()
            elif items and cells[0] == "Consignee":
                rest = filled[1:]
                if rest:
                    items[-1]["consignee"] = rest[0]
                for part in rest[1:]:
                    qty = re.fullmatch(r"([\d.,]+)\s+(.+)", part)
                    if qty and parse_amount(qty.group(1)) is not None:
                        items[-1]["quantity"] = parse_amount(qty.group(1))
                        items[-1]["unit"] = qty.group(2).strip()
                    elif not items[-1]["state"]:
                        items[-1]["state"] = part
            elif items and cells[0].startswith("UVAM Item ref"):
                items[-1]["item_ref"] = filled[1] if len(filled) > 1 else ""
    return items


def _schedules(tables: list[list[list]]) -> list[dict]:
    """Format 2: schedules of the SCHEDULE table, each with its item rows."""
    schedules: list[dict] = []
    for table in tables:
        active = False
        for row in table:
            cells = [_cell(c) for c in row]
            joined = " ".join(cells)
            if cells and cells[0].startswith("S.No") and "Item Code" in joined:
                active = True
                continue
            if not active:
                continue
            filled = [c for c in cells if c]
            if not filled:
                continue
            if filled[0].startswith("Schedule"):
                amount = next((parse_amount(c) for c in reversed(filled[1:]) if parse_amount(c) is not None), None)
                title = re.sub(r"^Schedule\s*\(\s*\)\s*", "", filled[0]).strip() or filled[0]
                schedules.append({"title": title, "amount": amount, "items": []})
            elif schedules and re.fullmatch(r"\d{1,4}", cells[0]):
                amounts = [parse_amount(c) for c in cells[2:] if re.fullmatch(r"[\d,]+\.\d{2}", c)]
                schedules[-1]["items"].append({"sno": int(cells[0]), "code": cells[1] if len(cells) > 1 else "",
                                               "amount": amounts[-1] if amounts else None, "description": ""})
            elif schedules and schedules[-1]["items"] and filled[0].startswith("Description"):
                schedules[-1]["items"][-1]["description"] = re.sub(r"^Description\s*:-?\s*", "", filled[0]).strip()
    return schedules


def _delivery(tables: list[list[list]]) -> list[dict]:
    """Supply tenders: the "Description | Delivery / Completion | Rate of Supply" table."""
    rows_out: list[dict] = []
    for table in tables:
        if not table or len(table[0]) < 2:
            continue
        header = [_cell(c) for c in table[0]]
        if not (header[0].startswith("Description") and re.match(r"Delivery\s*/\s*Completion", header[1])):
            continue
        for row in table[1:]:
            cells = [_cell(c) for c in row] + ["", ""]
            if cells[1]:
                rows_out.append({"applies_to": cells[0], "delivery": cells[1],
                                 "terms": "" if cells[2] in ("", "---") else cells[2]})
    return rows_out


def _conditions(section: list[tuple], vocab) -> list[dict]:
    """Rows of the condition tables in one section, under the sub-heading that precedes them.

    Header: ``S.No. | Description | Template | Condition Applicability | Confirmation
    Required | Remarks Allowed | Documents Uploading`` (some sections omit columns). A row
    without a number continues the previous condition (the table broke across a page).
    """
    conditions: list[dict] = []
    group, heading_lines = None, []
    for kind, payload in section:
        if kind == "line":
            heading_lines.append(payload.strip())
            continue
        if heading_lines:                                # a sub-heading may wrap over several lines
            group = " ".join(heading_lines).rstrip(":").strip()
            heading_lines = []
        text_col, docs_col = 1, None
        for cells in payload:
            if not any(cells):
                continue
            if cells[0].startswith("S.No"):
                text_col = next((i for i, c in enumerate(cells) if c.startswith("Description")), 1)
                docs_col = next((i for i, c in enumerate(cells) if c.startswith("Documents")), None)
                continue
            text = cells[text_col] if text_col < len(cells) else ""
            docs = cells[docs_col] if docs_col is not None and docs_col < len(cells) else ""
            if re.fullmatch(r"\d{1,3}", cells[0]):
                conditions.append({"group": group, "sno": int(cells[0]), "text": text, "documents": docs})
            elif conditions and text:
                conditions[-1]["text"] = join_texts(conditions[-1]["text"], text, vocab)
    return [c for c in conditions if c["text"]]


def parse_nit(path: str | Path) -> dict:
    """Parse one NIT PDF. Never raises for a readable PDF; see ``status`` in the result."""
    with pdfplumber.open(path) as pdf:
        page_texts = [page.extract_text() or "" for page in pdf.pages]
        n_pages = len(page_texts)
        full_text = "\n".join(page_texts)
        if n_pages == 0 or len(full_text.strip()) < MIN_CHARS_PER_PAGE * n_pages:
            return {"status": "scanned", "pages": n_pages, "text": full_text, "format": None}
        raw_blocks = _read_blocks(pdf)

    vocab = _vocabulary(raw_blocks)
    blocks = [(kind, _table_text(payload, vocab) if kind == "table" else payload) for kind, payload in raw_blocks]
    tables = [payload for kind, payload in blocks if kind == "table"]
    sections = _sections(blocks)
    first_lines = [line.strip() for line in page_texts[0].splitlines() if line.strip()]

    if "ITEM DETAILS" in sections:
        fmt = "supply"
    elif "SCHEDULE" in sections:
        fmt = "works"
    else:
        fmt = None

    return {
        "status": "ok",
        "pages": n_pages,
        "format": fmt,
        "text": full_text,
        "org_name": first_lines[0] if first_lines else "",
        "header": _header_pairs(tables),
        "items": _items(tables) if fmt == "supply" else [],
        "schedules": _schedules(tables) if fmt == "works" else [],
        "delivery": _delivery(tables),
        "eligibility": _conditions(sections.get("ELIGIBILITY CONDITIONS", []), vocab),
    }
