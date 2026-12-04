You extract public-procurement data from one tender notice for the DGMarket database.

Source: {{source}}
Already extracted by rules (do not change): {{known}}

Return JSON only, in this shape:
{"fields": {"<field>": {"value": <value>, "evidence": "<short snippet copied exactly from the notice>"}}}

Fill only these fields: {{fields}}

Rules
- Use only what the notice states. If a field is not stated, give "value": null. Never guess.
- "evidence" must be copied character for character from the notice text below.
- Numbers must be numbers that appear in the notice (no currency symbols, no separators).
- Dates with time: YYYY/MM/DD HH:MM:SS. Dates without time: YYYY-MM-DD.
- notice_contract_type is one of: Service, Works, Supply, Consultancy, Non consultancy.
- notice_title is the English title, every word capitalised; notice_summary_english is the
  English description. Translate faithfully, keep names, reference numbers and codes unchanged,
  and use standard procurement terms (tender, lot, contracting authority, award, bid security).

Notice text
-----------
{{notice}}
