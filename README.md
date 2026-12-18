# VoltView bill parser: Cloudberry water bills

This parser turns supplier bill PDFs into checked, structured data: one JSON record per document, and a spreadsheet the customer can use without any setup.

It was built for Cloudberry Hospitality's 28 Unicorn Water documents, covering December 2024 to November 2026.

## What's in here

| Path | What it is |
|---|---|
| `outputs/Cloudberry water bills.xlsx` | The spreadsheet for Hannah. Tabs: Start here, Bills, Monthly, Things to check, Usage trend, Charge lines, Meter readings |
| `outputs/json/` | One JSON file per document, in the format the API returns |
| `outputs/batch.json` | All documents plus the checks run across bills and the findings |
| `outputs/cloudberry_layout_example/` | The same data in an example of the customer's own column layout (see `config/`) |
| `schema/document.schema.json` | The output contract (JSON Schema) |
| `docs/SPEC.md` | How the output is structured and why, the API, and the list of checks |
| `docs/DOCUMENT_HANDLING.md` | What happens to each kind of document the parser might be sent |
| `docs/hostile_test_results.md` | A real run with 8 awkward files added (duplicate, scan, missing page, other supplier, and others) |
| `voltview_bills/` | The code: `extract` → `templates/` or `ai_fallback` → `validate` → `insights` → `export_xlsx` |
| `api.py` | A local HTTP API (FastAPI) |
| `tests/` | Tests, plus the script that builds the awkward test files |

## Run it

```bash
pip install -r requirements.txt

# Parse a folder and write the JSON and the spreadsheet
python -m voltview_bills.cli samples outputs --no-ai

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
  - Water use is up about 430 litres a day against last year, by the same amount in every period. That looks like a leak, roughly £790 a year.
  - 22 of 24 bills end on an estimated reading, and both February estimates were more than double the real use.
  - Prices rose about 11–12% in each of April 2025 and April 2026.
- Speed: about 0.13 seconds per document on the fixed-rules path.
