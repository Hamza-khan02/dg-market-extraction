"""Excel accuracy report.

Sheets
------
Summary         per source: records, schema-valid, routed valid / review, overall accuracy
Field accuracy  per source and field: match / mismatch / missing / extra and accuracy
Fill rate       per source and field: how often the samples vs. the engine have a value
Known defects   field differences explained by known errors in the client samples
Review reasons  why records were routed to review
Differences     every mismatch / missing value (record, field, engine value, sample value)
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..postprocess.defaults import is_empty
from ..settings import Settings
from .compare import accuracy
from .runner import Evaluated, by_source

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True)

# Differences that come from known errors in the client's sample records (see README).
KNOWN_DEFECTS = [
    ("in_mahatenders_spn", "notice_deadline",
     "Sample stores PM deadlines 12 hours early (e.g. 06:00 PM saved as 06:00). Engine keeps the page time."),
    ("in_mahatenders_spn", "identifier",
     "Follows from the deadline defect above: the identifier contains the deadline."),
    ("in_ireps_spn", "publish_date",
     "Sample has the date only (00:00:00). Engine takes the publishing time from the NIT PDF."),
    ("in_ireps_spn", "local_title",
     "Sample keeps the PDF's line-wrap splits inside words ('outer d iameter', 'Warranty Peri od'). "
     "Engine rejoins them; the comparison ignores whitespace, so these still count as matches."),
    ("gb_findtenserv_spn", "notice_deadline",
     "Sample always assumes publish date + 15 days; engine reads the real 'Tender submission deadline'."),
    ("gb_findtenserv_ca", "customer_details.customer_nuts",
     "Sample keeps a leading ': ' (\": UKI73 - Ealing\"); engine stores the clean value."),
    ("gb_findtenserv_ca", "customer_details.org_address",
     "Sample concatenates address parts without spaces and appends 'Contact name: ...'."),
    ("gb_findtenserv_ca", "lot_details.lot_cpvs",
     "Sample lot CPVs are often unrelated defaults (e.g. 45000000/45230000 on IT contracts)."),
    ("eu_tedeuropa_spn", "customer_details.org_name",
     "Some samples take the e-sender or the review body as the buyer; engine uses the organisation with role 'Buyer'."),
    ("eu_tedeuropa_ca", "customer_details.org_name",
     "Some samples take the e-sender or the review body as the buyer; engine uses the organisation with role 'Buyer'."),
    ("fr_marcheson_spn", "notice_deadline",
     "Sample has the date only; engine adds the time from 'Date et heure limite de réception des plis'."),
    ("fr_marcheson_ca", "customer_details.org_email",
     "E-mail is masked as '[email protected]' in the stored page; the sample takes it from the RSS/XML feed."),
]


def _write(ws, header: list[str], rows: list[list], widths: dict[int, int] | None = None) -> None:
    ws.append(header)
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for index, name in enumerate(header, start=1):
        width = (widths or {}).get(index) or min(max(len(str(name)) + 2, 12), 60)
        ws.column_dimensions[get_column_letter(index)].width = width


def _short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def write_report(evaluated: list[Evaluated], settings: Settings, path: Path | None = None) -> Path:
    tables = by_source(evaluated)
    groups: dict[str, list[Evaluated]] = defaultdict(list)
    for item in evaluated:
        groups[item.loaded.raw.script_name].append(item)

    book = Workbook()
    ws = book.active
    ws.title = "Summary"
    rows = []
    for source, items in groups.items():
        totals = Counter()
        for row in tables[source].values():
            totals.update(row)
        filled = totals["match"] + totals["mismatch"] + totals["missing"]
        attachments = Counter(i.result.attachment.status for i in items)
        rows.append([
            source, len(items), sum(not i.result.schema_errors for i in items),
            sum(i.result.status == "valid" for i in items), sum(i.result.status == "review" for i in items),
            round(totals["match"] / filled, 3) if filled else None, totals["extra"],
            ", ".join(f"{k} {v}" for k, v in attachments.items() if k != "not_required") or "-",
        ])
    _write(ws, ["source", "records", "schema-valid", "routed valid", "routed review",
                "accuracy vs samples (all sample-filled fields)", "values added that samples lack", "attachments"],
           rows, {1: 22, 6: 22, 7: 18, 8: 40})
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=6):
        row[0].number_format = "0.0%"
    ws.append([])
    ws.append([f"Generated {datetime.now():%Y-%m-%d %H:%M} | LLM: {settings.llm} | attachments: "
               f"{'on' if settings.use_attachments else 'off'} | accuracy = matches / fields where the sample has a value"])

    ws = book.create_sheet("Field accuracy")
    rows = []
    for source, table in tables.items():
        for name, row in table.items():
            if row["match"] + row["mismatch"] + row["missing"] + row["extra"] == 0:
                continue
            rows.append([source, name, row["match"], row["mismatch"], row["missing"], row["extra"], accuracy(row)])
    _write(ws, ["source", "field", "match", "different", "missing", "extra (engine only)", "accuracy"], rows, {1: 22, 2: 42})
    for row in ws.iter_rows(min_row=2, min_col=7, max_col=7):
        row[0].number_format = "0%"

    ws = book.create_sheet("Fill rate")
    rows = []
    for source, items in groups.items():
        fields = [k for k in items[0].loaded.gold if k not in ("notice_text", "notice_url", "crawled_at", "script_name")]
        for name in fields:
            gold = sum(not is_empty(i.loaded.gold.get(name)) for i in items)
            got = sum(not is_empty(i.result.record.get(name)) for i in items)
            if gold or got:
                rows.append([source, name, len(items), gold, got, got - gold])
    _write(ws, ["source", "field", "records", "filled in samples", "filled by engine", "difference"], rows, {1: 22, 2: 32})

    ws = book.create_sheet("Known defects")
    rows = []
    for source, name, explanation in KNOWN_DEFECTS:
        row = tables.get(source, {}).get(name)
        if row:
            rows.append([source, name, row["mismatch"] + row["missing"], explanation])
    _write(ws, ["source", "field", "differences", "explanation"], rows, {1: 22, 2: 34, 4: 100})

    ws = book.create_sheet("Review reasons")
    counter = Counter()
    for item in evaluated:
        for reason in item.result.review_reasons:
            label = f"schema: {reason.get('detail', '')[:80]}" if reason["reason"] == "schema_violation" else reason["reason"]
            counter[(item.loaded.raw.script_name, reason["field"], label)] += 1
    _write(ws, ["source", "field", "reason", "records"], [[*k, v] for k, v in sorted(counter.items())], {1: 22, 2: 26, 3: 60})

    ws = book.create_sheet("Differences")
    rows = []
    for item in evaluated:
        for fr in item.fields:
            if fr.outcome in ("mismatch", "missing"):
                rows.append([item.loaded.raw.script_name, item.loaded.raw.ref, fr.field, fr.outcome, _short(fr.got), _short(fr.gold)])
    _write(ws, ["source", "record", "field", "outcome", "engine value", "sample value"], rows, {1: 22, 2: 44, 3: 34, 5: 60, 6: 60})

    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    path = path or settings.reports_dir / f"accuracy_{datetime.now():%Y-%m-%d-%H-%M-%S}.xlsx"
    book.save(path)
    return path
