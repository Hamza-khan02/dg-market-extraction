"""Validation of output records against the client's ``schema.json`` (Draft 2020-12).

The schema describes an *array* of tenders; records are validated one at a time against
the ``tender`` definition so that every problem can be reported per record and per field.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from ..settings import Settings

_format_checker = FormatChecker()


@_format_checker.checks("uri")
def _is_uri(value) -> bool:
    return not isinstance(value, str) or bool(re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:\S+$", value))


@dataclass(frozen=True)
class SchemaError:
    path: str       # e.g. "lot_details/0/lot_title"
    field: str      # top-level field the error belongs to
    message: str

    def as_dict(self) -> dict:
        return {"field": self.field, "path": self.path, "reason": "schema_violation", "detail": self.message}


@lru_cache(maxsize=4)
def load_schema(path: str | None = None) -> dict:
    path = path or str(Settings().schema_path)
    return json.loads(Path(path).read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def _tender_validator(path: str | None = None) -> Draft202012Validator:
    schema = load_schema(path)
    tender_schema = {"$ref": "#/$defs/tender", "$defs": schema["$defs"]}
    return Draft202012Validator(tender_schema, format_checker=_format_checker)


def schema_fields(path: str | None = None) -> list[str]:
    """The top-level field names of a tender, in schema order."""
    return list(load_schema(path)["$defs"]["tender"]["properties"])


def title_placeholders(path: str | None = None) -> list[str]:
    """Placeholder titles the schema rejects ("As Per Boq", "Refer Tender Document"...)."""
    props = load_schema(path)["$defs"]["tender"]["properties"]
    return list(props["notice_title"]["not"]["enum"])


def validate_record(record: dict, path: str | None = None) -> list[SchemaError]:
    errors = []
    for err in sorted(_tender_validator(path).iter_errors(record), key=lambda e: list(map(str, e.absolute_path))):
        parts = [str(p) for p in err.absolute_path]
        if err.validator == "required" and not parts:
            missing = re.match(r"'([^']+)' is a required property", err.message)
            parts = [missing.group(1)] if missing else parts
        message = err.message
        if len(message) > 300:
            message = message[:300] + "..."
        errors.append(SchemaError("/".join(parts), parts[0] if parts else "", message))
    return errors
