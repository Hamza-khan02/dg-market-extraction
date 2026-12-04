"""De-duplication of re-crawled records.

Re-crawls return the same notice with slightly different HTML (session tokens, ads),
so the raw text cannot be hashed directly. The key is the source, the notice URL
without volatile query parameters, and a hash of the *cleaned* text.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .html_clean import clean_html
from .loader import LoadedRecord

_VOLATILE = {"origin", "p", "sessionid", "jsessionid", "utm_source", "utm_medium", "utm_campaign"}
_DIGITS = re.compile(r"\d+")


def canonical_url(url: str) -> str:
    parts = urlsplit(url or "")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in _VOLATILE]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))


def content_hash(notice_text: str) -> str:
    text = clean_html(notice_text).text
    return hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()


def dedup_key(record: LoadedRecord, use_content: bool = False) -> str:
    raw = record.raw
    key = f"{raw.script_name}|{canonical_url(raw.notice_url)}"
    if use_content or not raw.notice_url:
        key += "|" + content_hash(raw.notice_text)
    return key


def deduplicate(records: list[LoadedRecord]) -> tuple[list[LoadedRecord], int]:
    """Keep the first record of every notice. Returns (unique records, number dropped)."""
    seen: set[str] = set()
    unique = []
    for record in records:
        key = dedup_key(record)
        if key in seen:
            continue
        seen.add(key)
        unique.append(record)
    return unique, len(records) - len(unique)
