# Runbook

## Daily operation

```bash
tx run path/to/scraper_output/            # a file or a folder of scraper JSON arrays
```

Outputs:

- `out/valid/<script_name>_<time>.json`: an array in the samples' shape, ready for the S3 "valid" folder
- `out/review/<script_name>_<time>.json`: the same records plus a `_review` block (`reasons`,
  `attachment_status`, `notes`)
- `logs/run_<time>.jsonl`: one line per record: status, attachment result, schema errors, flags

Downloads are cached in `data/downloads/` by URL. A rerun downloads nothing. `--offline` never
touches the network.

## Review reasons

| Reason | Meaning | What to do |
|---|---|---|
| `schema_violation` | A value breaks `schema.json`; `path` and `detail` show where | Fix the field, or the extractor if it repeats |
| `needs_translation` | Non-English notice, AI step off | Translate title/summary, or enable the AI step |
| `cpv_needs_classification` / `cpv_category_unmapped` | CPV came from a provisional default | Set the CPV; add the mapping to the profile |
| `value_not_on_page_and_boq_unavailable` | Mahatenders value is "NA" and the BOQ could not be read | Check the BOQ manually; see `attachment_status` |
| `nit_pdf_unavailable` | IREPS PDF could not be downloaded or read | Retry later (the portal is normally stable) |
| `placeholder_title_without_description` | Title is in the client `title_list` and there is no description to use instead | Take the title from the documents |
| `ai_value_without_evidence` | The AI proposed a value not found in the notice; it was rejected | Check the notice |
| `llm_unavailable` | AI provider error or timeout | Rerun; the record keeps the rule values |
| `unknown_source` | No profile/extractor for this `script_name` | Add a profile and an extractor |

## Common problems

| Symptom | Cause | Fix |
|---|---|---|
| `attachment_failed: HTTP 403 (InvalidObjectState)` | File on the mirror is in S3 Glacier Deep Archive | Restore it in S3, or put the file in `data/downloads/` under its cached name |
| `NIT PDF has no text layer (scanned)` | Image-only PDF | OCR is not in the MVP; review manually |
| Many `schema_violation` on one field after a portal change | Page layout changed | `tx demo --source <script> --index N` to compare, then adjust `sources/<family>.py` |
| Unicode errors in the console on Windows | Code page | The CLI forces UTF-8; for your own scripts set `PYTHONIOENCODING=utf-8` |

## Changing business rules

- Static values, code tables, CPV mappings, identifier recipe: `config/profiles/<family>.yaml`
- Placeholder titles: read from `config/schema.json` (`notice_title` → `not.enum`), so updating the
  schema updates the rule
- Assumed deadline (publish + 15 days when a non-award notice has none):
  `postprocess/rules.py::assume_deadline`

After any change: `python -m pytest` and `tx evaluate` (accuracy must not drop; the floors in
`tests/integration/test_gold.py` enforce the main ones).

## Enabling an AI provider (after client approval)

1. Add a class with `name`, `enabled = True` and `extract(prompt, schema) -> dict` to
   `ai/llm_client.py`, returning `{"fields": {name: {"value": ..., "evidence": "..."}}}`.
2. Register it in `get_llm()`, and read the API key from an environment variable (never commit it).
3. Run `tx evaluate --llm <name>` and compare the report with the rules-only run.

Every AI value must pass the evidence check, or it is rejected and flagged. A record that still fails
the schema gets one repair attempt with the validator messages, then goes to review.
