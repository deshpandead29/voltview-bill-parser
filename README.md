# VoltView bill parser: Cloudberry water bills

This parser turns supplier bill PDFs into checked, structured data: one JSON record per document, and a spreadsheet the customer can use without any setup.

It was built for Cloudberry Hospitality's 28 Unicorn Water documents, covering December 2024 to November 2026.

## What's in here

| Path | What it is |
|---|---|
| `dashboard/` | The dashboard Hannah gets as a link: two tabs, "What needs you" (one decision, the leak, other findings) and "Check payments" (tick each payment off against the bank, with the bill and its proof side by side). `build_data.py` builds its data from `outputs/batch.json`; `index.html` is the page. This is the source of the live dashboard (link in the write-up). It runs on claude.ai and doesn't open as a standalone file. Why it looks the way it does: `docs/DASHBOARD_REDESIGN.md` |
| `outputs/Cloudberry water bills.xlsx` | The spreadsheet for Hannah and Priya, three tabs. **Summary**: what needs you, what we found (the leak, two supplier mistakes, the price rises) and the totals. **Bills**: every document, oldest first, with its status, where the payment was seen, a yellow "Found on bank statement" column for finance and an Open link to the PDF. **Checks**: what we checked on each bill, and what didn't add up. Run the CLI to copy the PDFs into `outputs/Bills/` so the links work |
| `outputs/json/` | One JSON file per document, in the format the API returns |
| `outputs/batch.json` | All documents plus the checks run across bills and the findings |
| `outputs/cloudberry_layout_example/` | The same data in an example of the customer's own column layout (see `config/`). The custom-layout command below writes a fresh copy to `outputs/custom/` |
| `schema/document.schema.json` | The output contract (JSON Schema) |
| `docs/HOW_THIS_WORKS.md` | One page for Hannah's team: what we do, what we never do, how to check us, and the trust plan |
| `docs/MANUAL_RUN.md` | What happened when the job was done by hand first, and what it changed |
| `config/accounts.example.json` | Per-account settings the bills don't contain, such as payment method. Copy it to `config/accounts.json` to use it: the API and CLI read that file, and without it every account's payment method is unknown, so unpaid bills are held with a question |
| `docs/SPEC.md` | How the output is structured and why, the API, and the list of checks |
| `docs/DOCUMENT_HANDLING.md` | What happens to each kind of document the parser might be sent |
| `docs/AI_FALLBACK_LIVE_RUN.md` | The AI fallback run live on 4 bills: what it got right, and the 3 problems the live run exposed and their fixes |
| `docs/hostile_test_results.md` | A real run with 8 awkward files added (duplicate, scan, missing page, other supplier, and others) |
| `docs/REAL_BILLS_TEST.md` | 13 real and sample bills from six other suppliers (Wave, Water Plus, United Utilities, TotalEnergies, Corona, EDF), with and without the AI reader |
| `docs/REVIEW_FIXES.md` | What three independent reviews (VoltView, Hannah, her bills checker) found, and what was fixed |
| `voltview_bills/` | The code: `extract` → `templates/` or `ai_fallback` → `validate` → `insights` → `export_xlsx` |
| `api.py` | The HTTP API (FastAPI). A live copy runs at https://voltview-bill-parser.onrender.com/docs |
| `tests/` | 61 tests (`test_robustness.py` holds the faults found in code review, each rebuilt from a sample bill), the script that builds the awkward test files, and `tests/followup/` (documents from the review: an overcharge, a re-saved duplicate, a second site, a supplier letter, a scanned page, an underpayment) |

## Run it

To try the API without installing anything, open https://voltview-bill-parser.onrender.com/docs, pick an endpoint, click "Try it out" and paste the key into the `x-api-key` box. The key is sent separately, not stored here. It's a free server: the first request can take a minute while it wakes up, and the 28-bill batch takes about a minute.

```bash
pip install -r requirements.txt

# Parse a folder and write the JSON and the spreadsheet
python -m voltview_bills.cli samples outputs --no-ai --as-of 2026-12-21

# The same, using the customer's own column layout
python -m voltview_bills.cli samples outputs/custom --no-ai --columns config/columns_cloudberry_example.json

# API: interactive docs at http://127.0.0.1:8000/docs
uvicorn api:app --reload
curl -F "file=@samples/2026-08-01_20010472022.pdf" http://127.0.0.1:8000/v1/documents

# Tests
python tests/make_hostile_docs.py samples tests/hostile
python -m pytest -q tests
```

The AI fallback for unfamiliar layouts only runs when `ANTHROPIC_API_KEY` is set and you don't pass `--no-ai`. Over the API it only runs with `?ai=true`. Everything else runs locally, and nothing leaves the machine.

## Results on the 28 documents

- All 28 were read by the fixed-rules template. None need a person to review them.
- 24 bills are counted. 2 bills were cancelled and replaced, and 2 credit notes are linked to the bills they cancel, so nothing is counted twice. Total billed is £30,252.10.
- Every payment on the account matches a counted bill, to the penny. The latest bill (£1,278.72) has no payment showing yet, because it would appear on the next bill.
- 2 bills contradict themselves. In both cases the amount charged was correct:
  - Aug 2026: one line shows £485.49 where 228 × £2.0925 = £477.09.
  - Oct 2025: the detail page total is £1,213.03, against £1,200.53 charged.
- Findings across all the bills:
  - Water use is up about 430 litres a day against last year, by the same amount in every period. That looks like a leak: about £790 a year, or about £480 if it's an underground pipe and the sewerage part is claimed back.
  - 22 of 24 bills end on an estimated reading, and both February estimates were about double the real use.
  - Prices rose about 12% in April 2025 and 11% in April 2026.
- Payment status: 23 bills are shown as paid, each with where the payment was seen. 2 are cancelled and 2 are credit notes. The newest bill (£1,278.72, due 15 December) is held with one question: does the account pay by Direct Debit or bank transfer?
- Every bill carries its own list of checks and results (17 per bill). 26 pass everything, and the 2 that contradict themselves fail one check each.
- A second read of every PDF with a different library (`tools/crosscheck.py`) matches the parser on all 140 fields compared.
- Speed: about 0.15 seconds per document on the fixed-rules path.
