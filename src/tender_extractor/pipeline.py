"""Per-record pipeline: clean -> enrich from attachments -> rules -> AI -> rules -> validate."""
from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field

from . import sources
from .ai.llm_client import LLMClient, NullLLM, apply_llm, repair_with_llm
from .attachments.enrich import enrich
from .ingest.html_clean import clean_html
from .ingest.loader import RawRecord
from .postprocess.defaults import empty_record
from .postprocess.rules import finalise
from .settings import Settings, load_profile
from .sources.base import INFO, REGISTRY, REVIEW, AttachmentData, Context, Flag
from .validate.schema_validator import SchemaError, validate_record

_loaded = False


def _load_sources() -> None:
    global _loaded
    if not _loaded:
        for module in pkgutil.iter_modules(sources.__path__):
            if module.name != "base":
                importlib.import_module(f"{sources.__name__}.{module.name}")
        _loaded = True


@dataclass
class Result:
    raw: RawRecord
    record: dict
    flags: list[Flag] = field(default_factory=list)
    schema_errors: list[SchemaError] = field(default_factory=list)
    attachment: AttachmentData = field(default_factory=AttachmentData)

    @property
    def review_reasons(self) -> list[dict]:
        reasons = [e.as_dict() | {"severity": REVIEW} for e in self.schema_errors]
        reasons += [f.as_dict() for f in self.flags if f.severity == REVIEW]
        return reasons

    @property
    def status(self) -> str:
        return "review" if self.review_reasons else "valid"

    def output(self) -> dict:
        """The record as written to disk (review records carry a ``_review`` block)."""
        if self.status == "valid":
            return self.record
        return self.record | {"_review": {
            "reasons": self.review_reasons,
            "attachment_status": self.attachment.status,
            "notes": [f.as_dict() for f in self.flags if f.severity == INFO],
        }}


def _static_fields(ctx: Context) -> dict:
    raw, profile = ctx.raw, ctx.profile
    static = dict(profile.get("static") or {})
    static.update((profile.get("by_kind") or {}).get(raw.kind) or {})
    fields = {
        "script_name": raw.script_name,
        "notice_url": raw.notice_url,
        "crawled_at": raw.crawled_at,
        "attachments": raw.attachments,
        "notice_text": raw.notice_text,
    }
    country = static.pop("country", None)
    if country:
        fields["performance_country"] = [{"performance_country": country}]
    state = static.pop("performance_state", None)
    if state:
        fields["performance_state"] = [{"performance_state": state}]
    fields.update(static)
    return fields


def process_record(raw: RawRecord, settings: Settings | None = None, llm: LLMClient | None = None,
                   fetcher=None) -> Result:
    _load_sources()
    settings = settings or Settings()
    llm = llm or NullLLM()
    profile = load_profile(raw.script_name, settings)
    ctx = Context(raw=raw, doc=clean_html(raw.notice_text), profile=profile, settings=settings)
    ctx.attach = enrich(ctx, fetcher)

    record = empty_record()
    record.update(_static_fields(ctx))
    extractor = REGISTRY.get(profile["family"])
    if extractor is None:
        ctx.flag("*", "unknown_source", REVIEW, f"no rule extractor for {raw.script_name}")
    else:
        try:
            record.update(extractor(ctx))
        except Exception as exc:  # one bad page must not stop the batch
            ctx.flag("*", "extractor_error", REVIEW, f"{type(exc).__name__}: {exc}")
    if ctx.attach.text:
        record["notice_text"] = raw.notice_text + "\n" + ctx.attach.text

    apply_llm(record, ctx, llm)
    finalise(record, ctx)
    errors = validate_record(record)
    if errors and repair_with_llm(record, ctx, llm, errors):     # one repair attempt, AI mode only
        finalise(record, ctx)
        errors = validate_record(record)
    return Result(raw=raw, record=record, flags=ctx.flags, schema_errors=errors, attachment=ctx.attach)
