"""Run the engine over a set of loaded records and compare with the sample values."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..ai.llm_client import LLMClient
from ..attachments.downloader import Fetcher
from ..ingest.loader import LoadedRecord
from ..pipeline import Result, process_record
from ..settings import Settings
from .compare import FieldResult, compare_records, summarise


@dataclass
class Evaluated:
    loaded: LoadedRecord
    result: Result
    fields: list[FieldResult] = field(default_factory=list)


def run_records(records: list[LoadedRecord], settings: Settings, llm: LLMClient | None = None,
                workers: int = 4, fetcher: Fetcher | None = None) -> list[Result]:
    """Process records in order. Threads only help the attachment downloads."""
    fetcher = fetcher or Fetcher(settings)

    def one(record: LoadedRecord) -> Result:
        return process_record(record.raw, settings, llm, fetcher)

    try:
        if workers <= 1 or len(records) < 2:
            return [one(r) for r in records]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(one, records))
    finally:
        fetcher.close()


def evaluate(records: list[LoadedRecord], results: list[Result]) -> list[Evaluated]:
    return [Evaluated(loaded, result, compare_records(result.record, loaded.gold))
            for loaded, result in zip(records, results)]


def by_source(evaluated: list[Evaluated]) -> dict[str, dict[str, dict[str, int]]]:
    """``{script_name: {field: {outcome: count}}}``."""
    grouped: dict[str, list[FieldResult]] = defaultdict(list)
    for item in evaluated:
        grouped[item.loaded.raw.script_name].extend(item.fields)
    return {source: summarise(fields) for source, fields in sorted(grouped.items())}


def examples(evaluated: list[Evaluated], source: str, field_name: str, outcomes=("mismatch", "missing"),
             limit: int = 5) -> list[tuple[str, object, object]]:
    found = []
    for item in evaluated:
        if item.loaded.raw.script_name != source:
            continue
        for result in item.fields:
            if result.field == field_name and result.outcome in outcomes:
                found.append((item.loaded.raw.ref, result.got, result.gold))
                if len(found) >= limit:
                    return found
    return found
