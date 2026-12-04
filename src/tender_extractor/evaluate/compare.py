"""Field-by-field comparison of an engine record with the client's sample ("gold") record.

Outcome per field:

* ``match``      - both filled and equal under the rule for that field
* ``mismatch``   - both filled, different
* ``missing``    - sample has a value, engine has none
* ``extra``      - engine has a value, sample has none (e.g. data taken from an attachment)
* ``both_empty`` - neither has a value

Rules: amounts equal within 0.5 %; code lists (CPV, country, state) compared as sets;
free text by token overlap; everything else exact after whitespace normalisation.
Text that differs only in whitespace is equal: PDF line wrapping splits words in some
sample values ("outer d iameter") that the engine rejoins.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..postprocess.defaults import is_empty

INPUT_ONLY = {"notice_text", "notice_url", "crawled_at", "script_name", "attachments"}
FREE_TEXT = {"local_description", "notice_summary_english", "eligibility", "lot_description",
             "lot_description_english", "org_address", "lot_title_english", "notice_title"}
SET_FIELDS = {"cpvs": "cpv_code", "performance_country": "performance_country",
              "performance_state": "performance_state", "lot_cpvs": "lot_cpv_code",
              "funding_agencies": "funding_agency"}
LIST_OF_DICTS = {"tender_criteria", "lot_criteria", "custom_tags"}
TEXT_OVERLAP_THRESHOLD = 0.9
AMOUNT_TOLERANCE = 0.005

_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class FieldResult:
    field: str
    outcome: str
    got: object = None
    gold: object = None


def _norm(value) -> str:
    return _WS.sub(" ", str(value)).strip()


def _same_text(a, b) -> bool:
    return _norm(a) == _norm(b) or _WS.sub("", str(a)) == _WS.sub("", str(b))


def token_overlap(a: str, b: str) -> float:
    """F1 overlap of word tokens (case-insensitive)."""
    ta, tb = _TOKEN.findall(str(a).lower()), _TOKEN.findall(str(b).lower())
    if not ta or not tb:
        return 0.0
    counts: dict[str, int] = {}
    for token in ta:
        counts[token] = counts.get(token, 0) + 1
    common = 0
    for token in tb:
        if counts.get(token, 0) > 0:
            counts[token] -= 1
            common += 1
    if not common:
        return 0.0
    precision, recall = common / len(tb), common / len(ta)
    return 2 * precision * recall / (precision + recall)


def values_equal(name: str, got, gold) -> bool:
    if name in SET_FIELDS:
        key = SET_FIELDS[name]
        return {str(x.get(key)) for x in got} == {str(x.get(key)) for x in gold}
    if name in LIST_OF_DICTS:
        return got == gold
    if isinstance(gold, bool) or isinstance(got, bool):
        return bool(got) == bool(gold)
    if isinstance(gold, (int, float)) and isinstance(got, (int, float)):
        if gold == got:
            return True
        return abs(got - gold) <= AMOUNT_TOLERANCE * max(abs(gold), abs(got))
    if name in FREE_TEXT:
        return _same_text(got, gold) or token_overlap(got, gold) >= TEXT_OVERLAP_THRESHOLD
    return _same_text(got, gold)


def compare_value(name: str, got, gold, label: str | None = None) -> FieldResult:
    label = label or name
    got_empty, gold_empty = is_empty(got), is_empty(gold)
    if got_empty and gold_empty:
        return FieldResult(label, "both_empty", got, gold)
    if gold_empty:
        return FieldResult(label, "extra", got, gold)
    if got_empty:
        return FieldResult(label, "missing", got, gold)
    return FieldResult(label, "match" if values_equal(name, got, gold) else "mismatch", got, gold)


def _compare_dict(got: dict, gold: dict, prefix: str, skip: tuple[str, ...] = ()) -> list[FieldResult]:
    names = [k for k in gold if k not in skip] + [k for k in got if k not in gold and k not in skip]
    return [compare_value(name, got.get(name), gold.get(name), f"{prefix}.{name}") for name in names]


def compare_records(got: dict, gold: dict) -> list[FieldResult]:
    """All field results for one record (top level, customer, lots, awards)."""
    results: list[FieldResult] = []
    for name in gold:
        if name in INPUT_ONLY or name in ("customer_details", "lot_details"):
            continue
        results.append(compare_value(name, got.get(name), gold.get(name)))

    got_customer = (got.get("customer_details") or [{}])[0]
    gold_customer = (gold.get("customer_details") or [{}])[0]
    results += _compare_dict(got_customer, gold_customer, "customer_details")

    got_lots, gold_lots = got.get("lot_details") or [], gold.get("lot_details") or []
    results.append(compare_value("lot_count", len(got_lots), len(gold_lots), "lot_details.#count"))
    for index in range(max(len(got_lots), len(gold_lots))):
        g = got_lots[index] if index < len(got_lots) else {}
        s = gold_lots[index] if index < len(gold_lots) else {}
        results += _compare_dict(g, s, "lot_details", skip=("award_details",))
        got_awards, gold_awards = g.get("award_details") or [], s.get("award_details") or []
        results.append(compare_value("award_count", len(got_awards), len(gold_awards), "award_details.#count"))
        for a in range(max(len(got_awards), len(gold_awards))):
            results += _compare_dict(got_awards[a] if a < len(got_awards) else {},
                                     gold_awards[a] if a < len(gold_awards) else {}, "award_details")
    return results


def summarise(results: list[FieldResult]) -> dict[str, dict[str, int]]:
    """``{field: {outcome: count}}``."""
    table: dict[str, dict[str, int]] = {}
    for result in results:
        row = table.setdefault(result.field, {"match": 0, "mismatch": 0, "missing": 0, "extra": 0, "both_empty": 0})
        row[result.outcome] += 1
    return table


def accuracy(row: dict[str, int]) -> float | None:
    """Share of sample-filled values the engine reproduced; ``None`` if the sample never has one."""
    filled = row["match"] + row["mismatch"] + row["missing"]
    return row["match"] / filled if filled else None
