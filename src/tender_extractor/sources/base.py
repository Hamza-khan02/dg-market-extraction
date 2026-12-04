"""Shared types for the per-source rule extractors."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..ingest.html_clean import CleanDoc
from ..ingest.loader import RawRecord
from ..settings import Settings

REVIEW = "review"   # record must be looked at by a person before publishing
INFO = "info"       # noted in the run log / report only


@dataclass
class Flag:
    field: str
    reason: str
    severity: str = INFO
    detail: str = ""

    def as_dict(self) -> dict:
        out = {"field": self.field, "reason": self.reason, "severity": self.severity}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass
class AttachmentData:
    """What the attachment step found for one record."""
    status: str = "not_required"          # not_required | ok | failed | skipped
    detail: str = ""
    text: str = ""                        # text to append to notice_text
    nit: dict = field(default_factory=dict)        # parsed IREPS NIT PDF
    boq: dict = field(default_factory=dict)        # parsed Mahatenders BOQ workbook


@dataclass
class Context:
    raw: RawRecord
    doc: CleanDoc
    profile: dict
    settings: Settings
    attach: AttachmentData = field(default_factory=AttachmentData)
    flags: list[Flag] = field(default_factory=list)

    def flag(self, field_name: str, reason: str, severity: str = INFO, detail: str = "") -> None:
        self.flags.append(Flag(field_name, reason, severity, detail))

    def static(self, name: str, default=None):
        return self.profile.get("static", {}).get(name, default)

    def customer(self, **values) -> dict:
        """A ``customer_details`` entry: profile statics (country, language...) plus ``values``."""
        from ..postprocess.defaults import customer
        merged = dict(self.profile.get("customer") or {})
        merged.update({k: v for k, v in values.items() if v is not None})
        return customer(**merged)

    def lookup(self, table: str, key, default=None):
        """Value from a profile lookup table (case-insensitive key)."""
        mapping = self.profile.get(table) or {}
        if key is None:
            return default
        key = str(key).strip()
        if key in mapping:
            return mapping[key]
        lowered = {str(k).lower(): v for k, v in mapping.items()}
        return lowered.get(key.lower(), default)


Extractor = Callable[[Context], dict]
REGISTRY: dict[str, Extractor] = {}


def register(family: str):
    def decorator(func: Extractor) -> Extractor:
        REGISTRY[family] = func
        return func
    return decorator


def clean_value(text) -> str | None:
    """Trimmed text, or ``None`` for empty / "NA" style placeholders."""
    if text is None:
        return None
    text = str(text).strip()
    if text.lower() in {"", "na", "n/a", "nil", "-", "--", "---", "not applicable", "none", "null"}:
        return None
    return text


def cpv_list(codes) -> list[dict]:
    """``["45000000", ...]`` -> ``[{"cpv_code": "45000000"}, ...]`` without duplicates."""
    seen, out = set(), []
    for code in codes or []:
        code = str(code).strip()[:8]
        if len(code) == 8 and code.isdigit() and code not in seen:
            seen.add(code)
            out.append({"cpv_code": code})
    return out


def lot_cpv_list(codes) -> list[dict]:
    return [{"lot_cpv_code": c["cpv_code"]} for c in cpv_list(codes)]
