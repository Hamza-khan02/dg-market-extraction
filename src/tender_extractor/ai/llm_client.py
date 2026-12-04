"""The AI step, behind one interface.

The engine runs without any model (``NullLLM``): deterministic rules fill what they
can and everything that needs a language model is flagged for review. A hosted or
self-hosted model is added by writing one adapter class with an ``extract`` method
and selecting it in ``get_llm``; nothing else in the engine changes.

Contract of ``extract(prompt, schema)``: return a dict
``{"fields": {<field name>: {"value": ..., "evidence": "<snippet copied from the notice>"}}}``.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Protocol

from ..sources.base import INFO, REVIEW, Context
from ..validate.evidence import TRANSLATION_FIELDS, is_supported
from ..validate.schema_validator import load_schema

PROMPT_DIR = Path(__file__).parent / "prompts"

# Fields a model may fill when the rules left them empty.
AI_FIELDS = (
    "notice_title", "notice_summary_english", "local_description", "eligibility",
    "contract_duration", "notice_contract_type", "type_of_procedure", "type_of_procedure_actual",
    "est_amount", "earnest_money_deposit", "notice_deadline",
)
MAX_PROMPT_CHARS = 60_000


class LLMClient(Protocol):
    name: str
    enabled: bool

    def extract(self, prompt: str, schema: dict) -> dict: ...


class NullLLM:
    """Rules-only mode: no model is called."""
    name = "none"
    enabled = False

    def extract(self, prompt: str, schema: dict) -> dict:
        return {"fields": {}}


class MockLLM:
    """Deterministic stand-in for tests: returns canned answers and records the prompts."""
    name = "mock"
    enabled = True

    def __init__(self, responses: list[dict] | Callable[[str, dict], dict] | dict | None = None):
        self.responses = responses if responses is not None else {"fields": {}}
        self.prompts: list[str] = []

    def extract(self, prompt: str, schema: dict) -> dict:
        self.prompts.append(prompt)
        if callable(self.responses):
            return self.responses(prompt, schema)
        if isinstance(self.responses, list):
            index = min(len(self.prompts) - 1, len(self.responses) - 1)
            return self.responses[index]
        return self.responses


def get_llm(name: str = "none") -> LLMClient:
    if name in ("none", "", None):
        return NullLLM()
    if name == "mock":
        return MockLLM()
    raise ValueError(
        f"LLM provider {name!r} is not configured. Add an adapter class in ai/llm_client.py "
        "and register it here once external AI use is approved.")


def output_schema(fields: tuple[str, ...]) -> dict:
    """JSON schema of the model answer: the requested fields, each with value + evidence."""
    props = load_schema()["$defs"]["tender"]["properties"]
    return {
        "type": "object",
        "properties": {"fields": {"type": "object", "properties": {
            name: {"type": "object",
                   "properties": {"value": props.get(name, {}), "evidence": {"type": ["string", "null"]}},
                   "required": ["value"]}
            for name in fields}}},
        "required": ["fields"],
    }


def build_prompt(record: dict, ctx: Context, fields: tuple[str, ...], errors: list[str] | None = None) -> str:
    template = (PROMPT_DIR / "extract.md").read_text(encoding="utf-8")
    text = ctx.doc.text
    if ctx.attach.text:
        text += "\n" + ctx.attach.text
    known = {k: record.get(k) for k in ("script_name", "local_title", "main_language", "currency", "notice_no")}
    prompt = (template
              .replace("{{source}}", ctx.raw.script_name)
              .replace("{{fields}}", ", ".join(fields))
              .replace("{{known}}", json.dumps(known, ensure_ascii=False))
              .replace("{{notice}}", text[:MAX_PROMPT_CHARS]))
    if errors:
        prompt += "\n\nYour previous answer failed validation. Correct these problems:\n- " + "\n- ".join(errors)
    return prompt


def _wanted(record: dict) -> tuple[str, ...]:
    non_english = (record.get("main_language") or "EN").upper() != "EN"
    wanted = []
    for name in AI_FIELDS:
        value = record.get(name)
        empty = value in (None, "", [], 0, 0.0) or (name == "type_of_procedure" and value == "Other")
        if name in TRANSLATION_FIELDS:
            if non_english or empty:
                wanted.append(name)
        elif empty:
            wanted.append(name)
    return tuple(wanted)


def _merge(record: dict, ctx: Context, answer: dict, fields: tuple[str, ...]) -> None:
    source = ctx.doc.text + "\n" + ctx.attach.text
    for name, item in (answer.get("fields") or {}).items():
        if name not in fields or not isinstance(item, dict):
            continue
        value, evidence = item.get("value"), item.get("evidence")
        if value in (None, "", []):
            continue
        if not is_supported(name, value, evidence, source):
            ctx.flag(name, "ai_value_without_evidence", REVIEW, f"rejected value {value!r}")
            continue
        record[name] = value
        ctx.flag(name, "filled_by_ai", INFO)


def apply_llm(record: dict, ctx: Context, llm: LLMClient) -> None:
    """Fill the fields the rules could not, or flag them when no model is available."""
    non_english = (record.get("main_language") or "EN").upper() != "EN"
    if not llm.enabled:
        if non_english:
            ctx.flag("notice_title", "needs_translation", REVIEW,
                     f"language {record.get('main_language')}: English title/summary need the AI step")
        return
    fields = _wanted(record)
    if not fields:
        return
    try:
        answer = llm.extract(build_prompt(record, ctx, fields), output_schema(fields))
    except Exception as exc:
        ctx.flag("*", "llm_unavailable", REVIEW, f"{type(exc).__name__}: {exc}")
        return
    _merge(record, ctx, answer, fields)


def repair_with_llm(record: dict, ctx: Context, llm: LLMClient, errors: list) -> bool:
    """One repair attempt: send the validator messages back to the model."""
    if not llm.enabled or not errors:
        return False
    fields = tuple(dict.fromkeys(e.field for e in errors if e.field in AI_FIELDS))
    if not fields:
        return False
    messages = [f"{e.path}: {e.message}" for e in errors if e.field in fields]
    try:
        answer = llm.extract(build_prompt(record, ctx, fields, messages), output_schema(fields))
    except Exception as exc:
        ctx.flag("*", "llm_unavailable", REVIEW, f"{type(exc).__name__}: {exc}")
        return False
    for name in fields:      # drop the invalid value first; the repaired one must earn its place
        record[name] = None
    _merge(record, ctx, answer, fields)
    return True
