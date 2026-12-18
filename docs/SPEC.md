# Spec: what the parser returns and why

## Two views of the same data

| View | For | Shape |
|---|---|---|
| JSON, one record per document | VoltView's API and partners' systems | `schema/document.schema.json` |
| Spreadsheet | Hannah's team | One row per bill, plus tabs for charge lines, readings and things to check. The Bills tab's columns come from a config file, so we can match her existing sheet |

Both views come from the same parse. The spreadsheet is a rendering of the JSON, so the two can't disagree.

## Decisions in the output

1. **One record per supplier document.** Each record carries `document.status` (`current`, `replacement`, `cancelled`, `credit_note`, `duplicate`, `needs_review`, `rejected`) and links between documents (`cancels`, `cancelled_by`, `replaces`, `replaced_by`).
    - A bill only counts towards totals when it is a `current` or `replacement` invoice.
    - A credit note is stored with negative amounts. If you sum every record (a ledger view), you get the account balance. If you sum only the counted records, you get the cost of water used. Hannah needs the second view, and finance needs the first.
2. **Money is integer pence, rates and quantities are decimal strings as printed.** There are no floats, so nothing rounds away. Page and line references are kept, so every number can be traced back to the PDF.
3. **Never auto-correct.** If a bill contradicts itself, we store what's printed, show the recalculated value next to it, and say which figure the supplier actually charged. Fixing it quietly would hide supplier mistakes from the customer, and catching those mistakes is part of the product.
4. **Meter readings are first-class.** Every reading is stored with its date and whether it's actual or estimated. Estimated readings cause most re-bills, so this matters.
5. **Every flag has a code and a plain-English action.** The `code`, `expected` and `found` fields are for systems. The `message` and `action` fields are what Hannah sees. Both are stored on one record, so the two can't drift apart.

## Routing

```
file ─ unreadable? (not a PDF / password / scan / damaged) ──> rejected, with a reason
     ─ known layout? ──> template (fixed rules) ──┐
     ─ unknown water bill + AI enabled ──> AI ────┼──> same checks ──> ok / check / needs_review
     ─ unknown, AI off, or not a water bill ──> needs_review, with a reason
```

The AI fallback:

- receives the PDF's text, not the file, with bank details, emails and phone numbers removed
- is told to copy numbers exactly as printed and never correct them
- answers in a fixed JSON Schema
- has its output put through the same arithmetic checks as the template path
- marks every document it reads as `AI_EXTRACTED`, so a person signs it off before it's final

Each document sends about 3,000 input tokens.

## Checks

On each document:

- Rate × quantity equals each line amount (to within 1p).
- The VAT on each line matches its VAT code.
- The lines add up to the page 1 water and wastewater totals.
- All the lines together explain the bill's whole total, so a line the parser missed sends the bill to review.
- The page 1 parts add up to the page 1 total.
- The detail page total agrees with page 1.
- Closing reading minus opening reading equals the consumption.
- The volume of water charged equals the volume read.
- The volume of sewerage charged equals the volume read × the return-to-sewer %.
- The standing-charge days equal the billing period.
- The readings cover the period exactly.
- The amount due equals this period's charges plus any balance brought forward.
- The previous balance plus account transactions equals the balance brought forward.

Across documents:

- Identical files are spotted by their SHA-256 hash.
- Two different files with the same document number are flagged.
- Each credit note is matched to the bill it cancels, and its amount must equal that bill.
- A cancelled bill with no replacement is flagged.
- Gaps and overlaps between billing periods are flagged.
- Each bill's opening reading must equal the previous bill's closing reading.
- A meter change is noted.

Findings (account level, framed as things to confirm):

- A constant step-up in daily use compared with the same period last year, measured between actual readings only. This is the leak signal.
- How often bills end on an estimated reading, and how far off the replaced estimates were.
- Unit price changes.

## API

| Method | Path | Returns |
|---|---|---|
| POST | `/v1/documents` | One document. Checks that bill only |
| POST | `/v1/batches` | All documents, plus cross-bill checks and findings |
| POST | `/v1/batches/xlsx?layout=default` | The spreadsheet, using `config/columns_<layout>.json` |
| GET | `/v1/schema` | The JSON Schema |

- Set `?ai=true` to allow the AI fallback.
- Set `VOLTVIEW_API_KEY` to require an `X-API-Key` header.
- Files are limited to 20 MB.
- Nothing is stored. Each request is parsed in memory and the result returned.
