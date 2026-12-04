# Tender extraction engine (DGMarket MVP)

Turns a raw scraper record — `notice_text` plus, for IREPS and Mahatenders, the attached
PDF / ZIP-BOQ — into the full DGMarket output JSON. Every record is checked against the
client's `schema.json`. Records that pass go to `out/valid/`; the rest go to `out/review/`
with a reason for each problem field. That mirrors the client's existing S3 (valid) and RDS (reconciliation) split.

The engine runs **rules-only** by default. The AI step (translation, free-text fields) sits behind one interface. It is
switched off until the client approves sending public tender text to an external model.

## Install

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

The client package goes in `data/gold/` (unzipped `input_matchbox_ai`). `data/`, `out/`,
`reports/` and `logs/` are excluded from version control.

## Use

```bash
tx profile                      # counts, sizes, fill rates and schema validity of the sample files
tx run                          # extract everything -> out/valid, out/review, logs/run_<time>.jsonl
tx run --source in_ireps        # one source (prefix of script_name)
tx evaluate                     # field-by-field comparison with the samples + reports/accuracy_<time>.xlsx
tx evaluate --source gb_findtenserv --examples 3     # show example differences per field
tx demo --source in_mahatenders_spn --index 0        # one record: engine value next to sample value
```

Options: `--no-attachments` (skip PDF/ZIP), `--offline` (cached downloads only), `--limit N`,
`--workers N`, `--llm none|mock`. Tests: `python -m pytest`. The 630-sample regression tests
are marked `gold` and are skipped when `data/gold` is missing.

## How it works

```
raw record ─► clean HTML ─► attachments (IREPS NIT PDF, Mahatenders ZIP→BOQ) ─► source rule extractor
          ─► AI step (off by default) ─► business rules ─► schema.json validation ─► valid/ or review/
```

| Module | What it does |
|---|---|
| `ingest/` | Loads scraper files (only the 5 input fields reach the engine, so sample values cannot leak), cleans HTML into label/value tokens, removes re-crawled duplicates |
| `attachments/` | Downloads with cache, retries, size cap and http(s)-only; IREPS NIT PDF parser (both formats); safe ZIP reader; NIC BOQ workbook parser (.xls/.xlsx) |
| `sources/` | One rule extractor per portal family; static values, code tables and identifier recipes live in `config/profiles/<family>.yaml` |
| `ai/` | `LLMClient` interface, `NullLLM` (rules-only), `MockLLM` (tests), prompt and JSON answer schema |
| `postprocess/` | Output templates in the samples' exact shape, title fallback (client `title_list`), title casing, assumed deadline, identifier |
| `validate/` | `schema.json` validation (Draft 2020-12) with field paths; evidence check for AI values |
| `evaluate/` | Field comparison with the samples and the Excel report |

Adding a portal = a profile YAML + one extractor module in `sources/`.

## Results on the client samples (rules-only, 24 Nov 2026)

567 unique records (630 minus 63 re-crawled duplicates). **566 of 567 pass `schema.json`.** The one that fails
is a Find a Tender notice with no CPV on the page; it is routed to review.

| Source | Records | Routed valid | Review | Main review reason |
|---|---:|---:|---:|---|
| Find a Tender (awards) | 289 | 288 | 1 | no CPV on page |
| Find a Tender (tenders) | 18 | 18 | 0 | – |
| Mahatenders (results) | 50 | 50 | 0 | – |
| Mahatenders (tenders) | 43 | 24 | 19 | value is "NA" on the page and the BOQ ZIP is not downloadable |
| IREPS | 50 | 0 | 50 | CPV needs the client's AutoCPV |
| TED | 50 | 5 | 45 | English title/summary need the AI step |
| Marchés Online | 67 | 0 | 67 | English title/summary need the AI step |

What the attachments add for IREPS: on all 49 tender notices the engine now fills
item details (`local_description`, `notice_summary_english`, `lot_details`), EMD and contract duration, plus
eligibility on 40. The samples had none of these. **`est_amount` stays empty**: none of the 50
supply-tender PDFs publishes an estimated value.

How these IREPS fields are built:

- `local_description` / `notice_summary_english`: one block per item (description, quantity, consignee
  and state), then the delivery terms. Works tenders list the name of work, the schedules with amounts,
  and the completion period.
- `eligibility`: the conditions as numbered points under their sub-heading (e.g. "Special Eligibility
  Criteria"), read row by row from the PDF table, with "(supporting documents mandatory)" where the
  tender requires them.
- `contract_duration`: the completion period, written as the Indian samples write it (`Days 45`,
  `Months 24`). It comes from the delivery table ("Completion : Within 45 Days") or "Period of
  Completion". The offer validity is not used, and a fixed date ("On or before 15-MAR-26") leaves it empty.
- Wide PDF cells wrap even inside a word ("outer d" / "iameter"). `attachments/linebreaks.py` rejoins
  these using the cell edge, punctuation and an English word list (`pyspellchecker`, plus Indian
  procurement terms such as "annexure"). On wrapped English test text it decides about 96 % of cut
  words and 98–99 % of between-word breaks correctly. The sample titles keep the split words, so the
  comparison treats text that differs only in whitespace as equal.

Field-level numbers are in `reports/accuracy_<time>.xlsx`. The "Known defects" sheet lists
differences caused by errors in the samples themselves (e.g. Mahatenders deadlines 12 hours early,
IREPS publish time missing).

## Known limitations

- **Mahatenders BOQ:** the sample ZIP links return `InvalidObjectState / DEEP_ARCHIVE` (S3 Glacier).
  The BOQ parser is built and tested on a workbook in the documented NIC layout, but has not run on real client files yet.
- **CPV codes:** IREPS (AutoCPV), Mahatenders (category mapping) and some Marchés Online pages get CPVs
  from client tables that were not supplied. Provisional tables inferred from the samples are in the
  profiles, and those records are flagged for review.
- **Translations:** without the AI step, non-English records keep the original-language title
  (title-cased) and are routed to review with `needs_translation`.
- **Marchés Online:** e-mail addresses are masked in the stored page (`[email protected]`). Award pages
  are free text, so winner details are only partly extracted.
- **Identifier recipes** were reverse-engineered from the samples (they reproduce 93/93 Mahatenders and
  50/50 TED identifiers, for example). Each profile marks them as provisional.
- OCR for scanned PDFs, AWS integration (S3/RDS) and scraper-side problems (CAPTCHA, VPN, speed) are out of scope for this MVP.

## Open questions for the client

1. Restore the Mahatenders ZIPs from deep archive, or send offline copies.
2. CPV mapping tables (IREPS AutoCPV, Mahatenders categories, Marchés Online categories) and the
   `notice_type` / `procurement_method` code tables.
3. The rule used to build `identifier`.
4. Should the engine reproduce sample values where they are wrong (Mahatenders deadline AM/PM,
   date-only publish times, assumed deadlines), or give the correct value?
5. Mahatenders results pages show "Awarded Value" at about 1/100 of "Contract Value"
   (e.g. 57,926 vs 5,792,644). Is the awarded value shown in a different unit?
6. Approval and provider for external AI.
7. IREPS `contract_duration`: the engine uses the delivery completion period ("Days 45"), not the
   offer validity, and leaves it empty when only a fixed delivery date is given. Is that the intended field?
