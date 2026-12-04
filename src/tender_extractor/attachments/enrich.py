"""Attachment enrichment: which sources need a document, and what was found in it.

* ``in_ireps``        - the NIT PDF (``viewNitPdf_*.pdf``)
* ``in_mahatenders``  - the "Download as zip file" archive with the BOQ workbook (tender notices)

A failed download or an unreadable file never stops the record: the status is
recorded and the source extractor decides whether a mandatory field is now missing.
"""
from __future__ import annotations

import zipfile

from ..sources.base import INFO, AttachmentData, Context
from .boq_reader import boq_text, parse_boq
from .downloader import Fetcher
from .ireps_nit import parse_nit
from .zip_reader import UnsafeArchive, read_boq_bytes

_default_fetcher: Fetcher | None = None


def _fetcher(ctx: Context, fetcher: Fetcher | None) -> Fetcher:
    global _default_fetcher
    if fetcher is not None:
        return fetcher
    if _default_fetcher is None or _default_fetcher.settings is not ctx.settings:
        _default_fetcher = Fetcher(ctx.settings)
    return _default_fetcher


def _nit_url(ctx: Context) -> str | None:
    for attachment in ctx.raw.attachments:
        url = attachment.get("external_url") or ""
        if "viewNitPdf" in url:
            return url
    url = ctx.raw.notice_url or ""
    return url if url.lower().endswith(".pdf") else None


def _zip_url(ctx: Context) -> str | None:
    for attachment in ctx.raw.attachments:
        url = attachment.get("external_url") or ""
        if (attachment.get("file_type") or "").lower() == "zip" or url.lower().endswith(".zip"):
            return url
    return None


def _ireps(ctx: Context, fetcher: Fetcher) -> AttachmentData:
    url = _nit_url(ctx)
    if not url:
        return AttachmentData("failed", "no NIT PDF link on the record")
    got = fetcher.fetch(url)
    if not got.ok:
        return AttachmentData(got.status, f"NIT PDF: {got.detail}")
    try:
        nit = parse_nit(got.path)
    except Exception as exc:            # corrupt / encrypted PDF
        return AttachmentData("failed", f"NIT PDF unreadable: {type(exc).__name__}: {exc}")
    if nit["status"] == "scanned":
        return AttachmentData("failed", "NIT PDF has no text layer (scanned); OCR is not part of the MVP")
    return AttachmentData("ok", f"NIT PDF, {nit['pages']} pages, format {nit['format']}", text=nit["text"], nit=nit)


def _mahatenders(ctx: Context, fetcher: Fetcher) -> AttachmentData:
    url = _zip_url(ctx)
    if not url:
        return AttachmentData("failed", "no ZIP attachment on the record")
    got = fetcher.fetch(url)
    if not got.ok:
        return AttachmentData(got.status, f"tender ZIP: {got.detail}")
    try:
        name, content = read_boq_bytes(got.path)
        boq = parse_boq(content, name)
    except (UnsafeArchive, FileNotFoundError, zipfile.BadZipFile) as exc:
        return AttachmentData("failed", f"tender ZIP: {type(exc).__name__}: {exc}")
    except Exception as exc:            # corrupt workbook
        return AttachmentData("failed", f"BOQ workbook unreadable: {type(exc).__name__}: {exc}")
    if boq["status"] != "ok":
        return AttachmentData("failed", f"no BOQ table found in {name}")
    return AttachmentData("ok", f"BOQ {name}, {len(boq['items'])} item(s)", text=boq_text(boq), boq=boq)


def enrich(ctx: Context, fetcher: Fetcher | None = None) -> AttachmentData:
    family, kind = ctx.profile.get("family"), ctx.raw.kind
    if family == "in_ireps":
        handler = _ireps
    elif family == "in_mahatenders" and kind != "ca":
        handler = _mahatenders
    else:
        return AttachmentData("not_required")
    if not ctx.settings.use_attachments:
        return AttachmentData("skipped", "attachment processing switched off")
    data = handler(ctx, _fetcher(ctx, fetcher))
    if data.status != "ok":
        ctx.flag("attachments", f"attachment_{data.status}", INFO, data.detail)
    return data
