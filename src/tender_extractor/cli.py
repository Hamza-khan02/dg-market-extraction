"""Command line: ``tx profile | run | evaluate | demo``."""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import click

from .ai.llm_client import get_llm
from .evaluate.compare import accuracy
from .evaluate.runner import by_source, evaluate, examples, run_records
from .ingest.dedup import deduplicate
from .ingest.html_clean import clean_html
from .ingest.loader import LoadedRecord, load_path
from .postprocess.defaults import is_empty
from .settings import Settings
from .validate.schema_validator import validate_record


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _settings(no_attachments: bool, offline: bool, llm: str) -> Settings:
    return Settings(use_attachments=not no_attachments, offline=offline, llm=llm)


def _load(path: str | None, settings: Settings, source: str | None, limit: int | None,
          dedup: bool = True) -> tuple[list[LoadedRecord], int]:
    records = list(load_path(path or settings.gold_dir))
    if source:
        records = [r for r in records if r.raw.script_name.startswith(source)]
    dropped = 0
    if dedup:
        records, dropped = deduplicate(records)
    if limit:
        records = records[:limit]
    return records, dropped


def _short(value, width: int = 110) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 3] + "..."


common = [
    click.argument("path", required=False, type=click.Path(exists=True)),
    click.option("--source", help="only records whose script_name starts with this (e.g. in_ireps)"),
    click.option("--limit", type=int, help="process at most N records"),
    click.option("--no-attachments", is_flag=True, help="do not download/parse PDFs and ZIPs"),
    click.option("--offline", is_flag=True, help="never use the network; cached downloads only"),
    click.option("--llm", default="none", show_default=True, help="AI provider: none (rules-only) or mock"),
    click.option("--workers", default=4, show_default=True, help="parallel workers for downloads"),
]


def with_common(func):
    for option in reversed(common):
        func = option(func)
    return func


@click.group()
def main() -> None:
    """DGMarket tender extraction engine."""
    _utf8()


@main.command()
@click.argument("path", required=False, type=click.Path(exists=True))
def profile(path: str | None) -> None:
    """Profile scraper files: counts, languages, sizes, fill rates, schema validity."""
    settings = Settings()
    records = list(load_path(path or settings.gold_dir))
    files: dict[str, list[LoadedRecord]] = defaultdict(list)
    for record in records:
        files[record.raw.source_file].append(record)
    click.echo(f"{'file':46} {'rec':>4} {'uniq':>4} {'invalid':>7} {'raw avg':>8} {'clean avg':>9} "
               f"{'value':>7} {'descr':>7} {'deadline':>8}  languages")
    for name, group in files.items():
        unique, _ = deduplicate(group)
        invalid = sum(bool(validate_record(r.gold)) for r in group)
        raw = sum(len(r.raw.notice_text) for r in group) // len(group)
        clean = sum(len(clean_html(r.raw.notice_text).text) for r in group) // len(group)
        fill = lambda f: f"{sum(not is_empty(r.gold.get(f)) for r in group)}/{len(group)}"
        langs = Counter(r.gold.get("main_language") for r in group)
        lang_text = ", ".join(f"{k} {v}" for k, v in langs.most_common(4)) + (" ..." if len(langs) > 4 else "")
        click.echo(f"{name[:46]:46} {len(group):>4} {len(unique):>4} {invalid:>7} {raw:>8} {clean:>9} "
                   f"{fill('est_amount'):>7} {fill('local_description'):>7} {fill('notice_deadline'):>8}  "
                   f"{len(langs)} ({lang_text})")
    unique, dropped = deduplicate(records)
    click.echo(f"\nTotal {len(records)} records, {len(unique)} unique notices ({dropped} re-crawled duplicates), "
               f"{sum(bool(validate_record(r.gold)) for r in records)} failing schema.json")


@main.command()
@with_common
@click.option("--out", type=click.Path(), help="output folder (default: <project>/out)")
def run(path, source, limit, no_attachments, offline, llm, workers, out) -> None:
    """Extract records and write out/valid and out/review JSON files."""
    settings = _settings(no_attachments, offline, llm)
    records, dropped = _load(path, settings, source, limit)
    started = time.time()
    results = run_records(records, settings, get_llm(llm), workers)
    elapsed = time.time() - started

    out_dir = Path(out) if out else settings.out_dir
    stamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    buckets: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for result in results:
        buckets[(result.status, result.raw.script_name)].append(result.output())
    for (status, script), items in sorted(buckets.items()):
        folder = out_dir / status
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{script}_{stamp}.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")

    log_dir = settings.root / "logs"
    log_dir.mkdir(exist_ok=True)
    with open(log_dir / f"run_{stamp}.jsonl", "w", encoding="utf-8") as log:
        for result in results:
            log.write(json.dumps({
                "record": result.raw.ref, "script_name": result.raw.script_name, "status": result.status,
                "attachment_status": result.attachment.status, "attachment_detail": result.attachment.detail,
                "schema_errors": [e.as_dict() for e in result.schema_errors],
                "flags": [f.as_dict() for f in result.flags]}, ensure_ascii=False) + "\n")

    click.echo(f"{len(results)} records processed in {elapsed:.1f}s "
               f"({len(results) / max(elapsed, 0.001) * 60:.0f} records/min); {dropped} duplicates skipped")
    click.echo(f"{'source':24} {'valid':>6} {'review':>7}   main review reasons")
    for script in sorted({r.raw.script_name for r in results}):
        group = [r for r in results if r.raw.script_name == script]
        reasons = Counter(f"schema: {reason['field']}" if reason["reason"] == "schema_violation" else reason["reason"]
                          for r in group for reason in r.review_reasons)
        click.echo(f"{script:24} {sum(r.status == 'valid' for r in group):>6} "
                   f"{sum(r.status == 'review' for r in group):>7}   "
                   + ", ".join(f"{k} x{v}" for k, v in reasons.most_common(4)))
    attachments = Counter(r.attachment.status for r in results if r.attachment.status != "not_required")
    if attachments:
        click.echo("attachments: " + ", ".join(f"{k} {v}" for k, v in attachments.items()))
    click.echo(f"output: {out_dir}")


@main.command(name="evaluate")
@with_common
@click.option("--examples", "n_examples", default=0, help="show N example differences per field")
@click.option("--field", "only_field", help="limit the console table to fields containing this text")
@click.option("--no-report", is_flag=True, help="do not write the Excel accuracy report")
def evaluate_cmd(path, source, limit, no_attachments, offline, llm, workers, n_examples, only_field, no_report) -> None:
    """Compare engine output with the sample values, field by field."""
    settings = _settings(no_attachments, offline, llm)
    records, dropped = _load(path, settings, source, limit)
    results = run_records(records, settings, get_llm(llm), workers)
    evaluated = evaluate(records, results)

    for script, table in by_source(evaluated).items():
        group = [e for e in evaluated if e.loaded.raw.script_name == script]
        valid = sum(e.result.status == "valid" for e in group)
        schema_ok = sum(not e.result.schema_errors for e in group)
        click.echo(f"\n=== {script}: {len(group)} records | schema-valid {schema_ok} | routed valid {valid}, "
                   f"review {len(group) - valid}")
        click.echo(f"{'field':44} {'match':>6} {'diff':>5} {'missing':>7} {'extra':>6} {'accuracy':>9}")
        for name, row in table.items():
            if only_field and only_field not in name:
                continue
            if row["match"] + row["mismatch"] + row["missing"] + row["extra"] == 0:
                continue
            acc = accuracy(row)
            click.echo(f"{name:44} {row['match']:>6} {row['mismatch']:>5} {row['missing']:>7} {row['extra']:>6} "
                       f"{'' if acc is None else f'{acc:8.0%}':>9}")
            if n_examples and (row["mismatch"] or row["missing"]):
                for ref, got, gold in examples(evaluated, script, name, limit=n_examples):
                    click.echo(f"      got : {_short(got)}\n      gold: {_short(gold)}")
        errors = Counter(f"{e.field}: {e.message[:70]}" for item in group for e in item.result.schema_errors)
        for message, count in errors.most_common(6):
            click.echo(f"  schema error x{count}: {message}")
    if not no_report:
        from .evaluate.report import write_report
        target = write_report(evaluated, settings)
        click.echo(f"\nreport: {target}")


@main.command()
@with_common
@click.option("--index", default=0, show_default=True, help="which record of the selection to show")
@click.option("--all-fields", is_flag=True, help="also show fields that are empty on both sides")
def demo(path, source, limit, no_attachments, offline, llm, workers, index, all_fields) -> None:
    """Show one record: engine value next to the sample value for every field."""
    settings = _settings(no_attachments, offline, llm)
    records, _ = _load(path, settings, source, limit)
    if not records:
        raise click.ClickException("no records selected")
    record = records[min(index, len(records) - 1)]
    item = evaluate([record], run_records([record], settings, get_llm(llm), 1))[0]
    result = item.result
    click.echo(f"record {record.raw.ref} ({record.raw.script_name})  status: {result.status}  "
               f"attachment: {result.attachment.status} {result.attachment.detail}")
    marks = {"match": "=", "mismatch": "X", "missing": "-", "extra": "+", "both_empty": " "}
    for fr in item.fields:
        if fr.outcome == "both_empty" and not all_fields:
            continue
        click.echo(f"[{marks[fr.outcome]}] {fr.field}\n      engine: {_short(fr.got, 150)}\n      sample: {_short(fr.gold, 150)}")
    for reason in result.review_reasons:
        click.echo(f"REVIEW {reason['field']}: {reason['reason']} {reason.get('detail', '')}")
    for flag in result.flags:
        if flag.severity == "info":
            click.echo(f"note   {flag.field}: {flag.reason} {flag.detail}")


if __name__ == "__main__":
    main()
