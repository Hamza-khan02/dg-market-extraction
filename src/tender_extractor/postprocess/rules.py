"""Business rules applied to every record after extraction."""
from __future__ import annotations

import re

from ..sources.base import INFO, REVIEW, Context
from ..validate.schema_validator import load_schema, title_placeholders
from .defaults import is_empty

_WS = re.compile(r"\s+")


def title_case(text: str | None) -> str | None:
    """``notice_title`` in the samples is the title with every word capitalised."""
    if not text:
        return text
    return text.title()


def is_placeholder_title(text: str | None) -> bool:
    """True for titles such as "As Per Boq" / "Refer Tender Document" (client title_list)."""
    if not text:
        return True
    # keep letters of every script (Greek, Cyrillic...), drop digits and punctuation
    norm = _WS.sub(" ", re.sub(r"[\W\d_]", " ", text)).strip().lower()
    if len(norm) < 3:
        return True
    for phrase in title_placeholders():
        p = phrase.lower().replace(":", "").strip()
        p = _WS.sub(" ", p)
        if norm == p or norm in (f"as {p}", f"please {p}") or (len(norm) <= len(p) + 12 and p in norm):
            return True
    return False


def apply_title_fallback(record: dict, ctx: Context) -> None:
    """If the local title is a placeholder, the description becomes the title."""
    title = record.get("local_title")
    if is_placeholder_title(title):
        description = record.get("local_description")
        if description and not is_placeholder_title(description):
            record["local_title"] = _WS.sub(" ", description).strip()[:4000]
            ctx.flag("local_title", "title_fallback_used", INFO, f"placeholder title {title!r} replaced by description")
        elif title:
            ctx.flag("local_title", "placeholder_title_without_description", REVIEW)


def _limits() -> dict[str, int]:
    props = load_schema()["$defs"]["tender"]["properties"]
    return {name: spec["maxLength"] for name, spec in props.items()
            if isinstance(spec, dict) and isinstance(spec.get("maxLength"), int) and name != "vat"}


def enforce_lengths(record: dict, ctx: Context) -> None:
    """Trim string fields to the schema ``maxLength`` instead of failing the record."""
    for name, limit in _limits().items():
        value = record.get(name)
        if isinstance(value, str) and len(value) > limit:
            record[name] = value[:limit].rstrip()
            ctx.flag(name, "truncated_to_schema_max_length", INFO, f"{len(value)} -> {limit}")


def build_identifier(record: dict, ctx: Context) -> str:
    """Identifier = concatenation of the fields listed in the profile (``identifier`` key).

    The recipe is inferred from the client samples and is provisional until the
    client confirms the construction rule.
    """
    parts = ctx.profile.get("identifier", {}).get(ctx.raw.kind) or ctx.profile.get("identifier", {}).get("default")
    if not parts:
        parts = ["script_name", "notice_no", "notice_type", "local_title", "publish_date", "notice_deadline"]
    out = []
    for part in parts:
        if part.startswith("="):
            out.append(part[1:])
            continue
        name, _, modifier = part.partition(":")
        value = record.get(name)
        if value is None and modifier == "none":
            value = "None"          # the client recipe renders an empty value as the text "None"
        if value is None or (name == "est_amount" and is_empty(value)):
            continue
        if modifier == "date" and isinstance(value, str) and len(value) >= 10:
            value = value[:10] + " 00:00:00"
        out.append(str(value))
    return "".join(out)[:4000]


ASSUMED_DEADLINE_DAYS = 15


def assume_deadline(record: dict, ctx: Context) -> None:
    """schema.json only allows an empty deadline on award notices (notice_type 7).

    Client convention (seen in the samples): when a tender notice states no deadline,
    the deadline is the publish date + 15 days and ``is_deadline_assumed`` is true.
    """
    if record.get("notice_deadline") or record.get("notice_type") == 7 or not record.get("publish_date"):
        return
    from datetime import datetime, timedelta
    try:
        published = datetime.strptime(record["publish_date"], "%Y/%m/%d %H:%M:%S")
    except ValueError:
        return
    record["notice_deadline"] = (published + timedelta(days=ASSUMED_DEADLINE_DAYS)).strftime("%Y/%m/%d %H:%M:%S")
    record["is_deadline_assumed"] = True
    ctx.flag("notice_deadline", "deadline_assumed_publish_plus_15_days")


def finalise(record: dict, ctx: Context) -> dict:
    apply_title_fallback(record, ctx)
    if not record.get("notice_title") and record.get("local_title"):
        record["notice_title"] = title_case(record["local_title"])
    enforce_lengths(record, ctx)
    # the identifier is built from the values as published, before any assumed deadline
    if not record.get("identifier"):
        record["identifier"] = build_identifier(record, ctx)
    assume_deadline(record, ctx)
    for number, lot in enumerate(record.get("lot_details") or [], start=1):
        if not lot.get("lot_number"):
            lot["lot_number"] = number
    return record
