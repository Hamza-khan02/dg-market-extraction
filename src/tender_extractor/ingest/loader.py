"""Loading scraper output.

A scraper file is a JSON array of records. The engine only ever sees a ``RawRecord``,
which carries the five input fields. The full sample record is kept separately as
``gold`` and is used by the evaluator alone, so results cannot leak from it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from ..settings import INPUT_FIELDS, doc_kind, source_family


@dataclass
class RawRecord:
    notice_text: str
    notice_url: str
    attachments: list
    script_name: str
    crawled_at: str
    source_file: str = ""
    index: int = 0

    @property
    def family(self) -> str:
        return source_family(self.script_name)

    @property
    def kind(self) -> str:
        return doc_kind(self.script_name)

    @property
    def ref(self) -> str:
        return f"{self.source_file}#{self.index}"


@dataclass
class LoadedRecord:
    raw: RawRecord
    gold: dict = field(repr=False, default_factory=dict)


def json_files(path: str | Path) -> list[Path]:
    """A single file, or every scraper JSON below a folder (``schema.json`` excluded)."""
    path = Path(path)
    if path.is_file():
        return [path]
    return sorted(p for p in path.rglob("*.json") if p.name != "schema.json")


def load_file(path: str | Path) -> list[LoadedRecord]:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = [data]
    records = []
    for index, item in enumerate(data):
        raw = RawRecord(
            notice_text=item.get("notice_text") or "",
            notice_url=item.get("notice_url") or "",
            attachments=[dict(a) for a in item.get("attachments") or []],
            script_name=item.get("script_name") or path.name.split("_2")[0],
            crawled_at=item.get("crawled_at") or "",
            source_file=path.name,
            index=index,
        )
        records.append(LoadedRecord(raw=raw, gold=item))
    return records


def load_path(path: str | Path) -> Iterator[LoadedRecord]:
    for file in json_files(path):
        yield from load_file(file)


assert set(INPUT_FIELDS) == {"notice_text", "notice_url", "attachments", "script_name", "crawled_at"}
