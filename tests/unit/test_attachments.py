"""ZIP safety, BOQ parsing and download behaviour (no network: httpx MockTransport)."""
from __future__ import annotations

import io
import zipfile

import httpx
import pytest
import xlwt

from tender_extractor.attachments.boq_reader import boq_text, parse_boq
from tender_extractor.attachments.downloader import Fetcher
from tender_extractor.attachments.zip_reader import UnsafeArchive, read_boq_bytes
from tender_extractor.settings import Settings


def make_boq_xls(items: list[tuple[str, float, str, float]]) -> bytes:
    """A workbook in the NIC "Percentage BoQ" layout shown in the client documentation."""
    book = xlwt.Workbook()
    sheet = book.add_sheet("BoQ1")
    sheet.write(0, 0, "Tender Inviting Authority: Executive Engineer, PWD Miraj")
    sheet.write(1, 0, "Name of Work: Construction work and supply of furniture")
    sheet.write(2, 0, "Contract No: 67")
    headers = ["Sl. No.", "Item Description", "Quantity", "Units", "Estimated Rate", "TOTAL AMOUNT Without Taxes", "TOTAL AMOUNT In Words"]
    for col, text in enumerate(headers):
        sheet.write(4, col, text)
    for col in range(7):
        sheet.write(5, col, col + 1)                     # column-number row of the template
    for row, (description, quantity, unit, rate) in enumerate(items, start=6):
        sheet.write(row, 0, row - 5)
        sheet.write(row, 1, description)
        sheet.write(row, 2, quantity)
        sheet.write(row, 3, unit)
        sheet.write(row, 4, rate)
        sheet.write(row, 5, quantity * rate)
        sheet.write(row, 6, "INR only")
    total_row = 6 + len(items)
    sheet.write(total_row, 1, "Total in Figures")
    sheet.write(total_row, 5, sum(q * r for _, q, _, r in items))
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def make_zip(tmp_path, members: dict[str, bytes]):
    path = tmp_path / "work.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_boq_single_and_multiple_items(tmp_path):
    content = make_boq_xls([("Excavation in all kinds of soil", 120.0, "Cum", 250.0),
                            ("Cement concrete 1:2:4", 40.0, "Cum", 5200.0)])
    archive = make_zip(tmp_path, {"6704.pdf": b"%PDF-1.4", "BOQ_2191244.xls": content})
    name, data = read_boq_bytes(archive)
    boq = parse_boq(data, name)
    assert boq["status"] == "ok"
    assert [i["description"] for i in boq["items"]] == ["Excavation in all kinds of soil", "Cement concrete 1:2:4"]
    assert boq["total"] == 120 * 250 + 40 * 5200
    assert boq["meta"]["name_of_work"].startswith("Construction work")
    assert "Total in Figures" in boq_text(boq)


def test_zip_path_traversal_is_rejected(tmp_path):
    archive = make_zip(tmp_path, {"../../evil.xls": b"x"})
    with pytest.raises(UnsafeArchive):
        read_boq_bytes(archive)


def test_zip_without_boq(tmp_path):
    archive = make_zip(tmp_path, {"a.pdf": b"1", "b.pdf": b"2"})
    with pytest.raises(FileNotFoundError):
        read_boq_bytes(archive)


def _fetcher(tmp_path, handler, **settings):
    s = Settings(root=tmp_path, request_pause=0, download_retries=2, **settings)
    return Fetcher(s, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_download_size_cap(tmp_path):
    fetcher = _fetcher(tmp_path, lambda request: httpx.Response(200, content=b"x" * 5000), download_max_bytes=1000)
    result = fetcher.fetch("https://example.org/big.pdf")
    assert result.status == "failed" and "larger than" in result.detail
    assert not list((tmp_path / "data" / "downloads").glob("*.pdf"))


def test_permanent_http_error_is_not_retried(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(403, text="<Error><Code>InvalidObjectState</Code></Error>")

    result = _fetcher(tmp_path, handler).fetch("https://documentsnetwork.info/x/work.zip")
    assert result.status == "failed" and "InvalidObjectState" in result.detail
    assert len(calls) == 1


def test_download_is_cached(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, content=b"%PDF-1.4 test")

    fetcher = _fetcher(tmp_path, handler)
    assert fetcher.fetch("https://ireps.gov.in/a/viewNitPdf_1.pdf").ok
    second = fetcher.fetch("https://ireps.gov.in/a/viewNitPdf_1.pdf")
    assert second.ok and second.from_cache and len(calls) == 1


def test_only_http_urls(tmp_path):
    assert _fetcher(tmp_path, lambda r: httpx.Response(200)).fetch("file:///etc/passwd").status == "failed"
