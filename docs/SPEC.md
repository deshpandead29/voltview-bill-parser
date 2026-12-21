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

## Payment status

Bills never say "paid". A payment only appears on the account page of a *later* bill. For each batch:

1. Every payment on any account page is collected once.
2. Each payment is matched to the earliest unpaid bill on the same account whose amount due equals the payment and which was issued on or before the payment date.
3. Every document then gets a `payment` block:
    - `status`: paid, settled, cancelled, credit, due, or overdue with no payment shown
    - `recommendation`: pay, hold, do_not_pay, none (Direct Debit), or query (the bill has a problem that may cost money, so it stays in front of the customer even if it's paid)
    - `evidence`: where the payment was seen
    - `question`, if a person has to answer something first
4. "Settled": a later bill shows nothing owing from earlier bills, even if the payment itself sits on a bill we don't have. A later bill whose own balance doesn't roll forward is not used as proof.
5. An unpaid bill is only marked **pay** when the account is known to pay by bank transfer (`config/accounts.json`). If the payment method is unknown, it is **held** with a question, because paying by transfer could pay a Direct Debit twice. The question includes the evidence for Direct Debit, for example every payment landing on its due date.
6. Payments that match no bill, gaps in the supplier's bill numbers, and a next bill that's overdue (judged against `as_of`) are all flagged at account level.

## Audit trail

Every document carries `validation.checks`: each check that applied, in plain English, with `passed` or `failed`. That's 17 checks for a bill and 14 for a credit note. The spreadsheet's Checks tab shows each bill's result ("17 of 17 checks passed") and what failed; the full list is in the JSON. This is what a reviewer uses in the first months, before they trust the output without re-checking.

## Routing

```
file ─ unreadable? (not a PDF / password / scan / damaged) ──> rejected, with a reason
     ─ known layout? ──> template (fixed rules) ──┐
     ─ unknown water bill + AI enabled ──> AI ────┼──> same checks ──> ok / check / needs_review
     ─ unknown, AI off, or not a water bill ──> needs_review, with a reason
```

The AI fallback:

- receives the PDF's text, not the file, with bank details, emails and phone numbers removed
- for a bill with any scanned page (no text layer), receives the PDF itself so it can read the page images. Those pages can't be redacted, so the result is marked `READ_FROM_SCAN` and records `redacted_before_sending: false`. With AI off, a part-scanned bill is held as `PARTLY_SCANNED` rather than read from half its text
- also says which utility the bill is for; anything but water is set aside as `UNSUPPORTED_UTILITY`
- is told to copy numbers exactly as printed and never correct them
- answers in a fixed JSON Schema
- has its output put through the same arithmetic checks as the template path
- marks every document it reads as `AI_EXTRACTED`, so a person signs it off before it's final

Each document sends about 3,000 input tokens.

## Checks

On each document:

- The bill number, issue date, account number and (for bills) due date were all found. A blank field sends the bill to review.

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
- A page with no text (a scan) on an otherwise readable bill is flagged, because nothing on it was read.

Every flag carries `money_pence` (how much more or less the customer was charged than the bill's own lines support) and `charged_correctly` (true, false or unknown). The spreadsheet's "Money at stake" column reads these, never the wording, and shows a bill's money once even when one problem trips several checks.

Across documents:

- Identical files are spotted by their SHA-256 hash.
- The same bill saved as a different file (a re-download, a re-save) is spotted by supplier, account, bill number, dates and amounts, and counted once.
- Two files with the same bill number but different dates or amounts: neither is counted until the supplier confirms which is real.
- Several accounts in one batch are flagged, and findings such as the leak are worked out per account.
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
- Set `?as_of=YYYY-MM-DD` to judge overdue and late bills against a date other than today. The payment method is read from `config/accounts.json`.
- Set `VOLTVIEW_API_KEY` to require an `X-API-Key` header.
- Files are limited to 20 MB.
- Nothing is stored. Each request is parsed in memory and the result returned.
