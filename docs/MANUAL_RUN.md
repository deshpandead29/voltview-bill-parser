# Doing the job by hand first

Before trusting the parser's design, the job was run by hand on 9 of the documents. One person played the admin who keys bills in, and another played the manager who approves them for payment. Both were played by AI agents acting as people: they read the PDFs page by page and typed values, with no code or extraction. The times are their estimates of human effort, not stopwatch measurements. The 14 minutes a bill sits inside the published range of 5 to 15 minutes per manually keyed invoice (AccountingWEB). Their logs are in `docs/manual_run/`.

## What it took

| | Admin (enters bills) | Manager (approves) |
|---|---|---|
| Time | 190 minutes for 9 documents from one site. That's about 14 minutes per document, plus catch-up and interruptions | 29 minutes. One bill still waiting days on Finance |
| Outcome | Recommended paying nothing | Approved £0. One bill (£1,643.33) on hold |
| Biggest time sink | Working out what had already been paid. She spotted it only because she remembered £953.65 from the previous bill | Rebuilding the account's history: paid or not, Direct Debit or not, which bills are missing |
| Missed | The August 2026 line error (£485.49 should be £477.09) | Same (only spotted outside the role) |
| Half-saw | High usage in August, put down to one month | Same |

The agents typed every figure correctly. Real people don't: published studies put manual entry errors at roughly 1.6–2% of fields on invoices. At 10 fields a row, that's a mistake in about 1 row in every 5 to 10.

## What it changed in the product

1. **Payment status on every bill**, with where the payment was seen. The manager's slow 29 minutes now happen automatically. On the same 9 documents, the parser reaches her exact conclusions: 4 paid, 2 settled, 1 cancelled, 1 credit, and 1 held with the payment-method question.
2. **A payment draft as the first tab** (now called To approve): pay, hold or don't pay, with the reason and a column for the manager's decision. The output is now something you approve, not something you rebuild.
3. **Missing-bill checks**: gaps in the supplier's bill numbers, and a next bill that's overdue.
4. **An audit trail on every bill**, plus a one-page "How this works", because the manager said she wouldn't let output go to Finance without seeing the evidence.
5. **A bug fix**: replacement bills print their due date one line lower, and the parser had missed it. The admin found it by typing it in.
