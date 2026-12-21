# What three reviews found, and what changed

Three reviews were run independently, each doing every step its person would. One was VoltView marking the take-home and running more documents through it. One was Hannah opening the spreadsheet. One was the colleague she'd ask to check it, who has keyed these bills by hand for a year and wrote her own extraction from the PDFs.

## What they confirmed

- The bills checker's own read of all 28 PDFs matched every field in the spreadsheet: 0 differences, including rounding and signs.
- The 23 payments (£28,973.38), the cancelled bills and credit notes, and the £30,252.10 total all held up. So did both supplier mistakes, the leak figures (428 L/day), the 22 of 24 estimated readings and the price rises.
- All 56 Open links point to the right bill, and every "payment seen on" note is true.

## What was wrong, and the fix

| Found by | Problem | Fix | Test |
|---|---|---|---|
| VoltView | A bill whose page 1 was £100 more than its charges was labelled "None: charged correctly", folded away as settled, and the extra £100 counted. The money column read a fixed phrase in the message | Flags now carry `money_pence` and `charged_correctly`. The money column reads those. A bill with a money problem gets "Query with supplier" and stays on the first tab even if paid. Its money is shown once, not once per check it fails | `test_real_overcharge_is_shown_as_money_and_kept_in_front` |
| VoltView | The same bill re-saved as a new file was counted twice (+£1,296.76) | Duplicates are matched by supplier, account, number, dates and amounts, not only by file hash. Same number with different amounts: neither is counted | `test_resaved_copy_of_a_bill_is_not_counted_twice`, `test_two_files_with_one_number_but_different_amounts_are_both_held` |
| Bills checker | Sorting the first tab made "Needs your decision" show £1,643.33 (a paid bill). Totals stopped at row 29, so a new bill was left out | Summaries count by a "Needs you" column and the payment columns. Totals sit above each table and run to row 2,000 | `test_spreadsheet_summary_survives_sorting_and_new_rows` |
| VoltView | A later bill showing £0 brought forward, after only part of the balance was paid, was taken as proof the earlier bill was settled | A balance that doesn't roll forward is now an error, and that bill isn't used as proof | `test_later_bill_with_a_balance_gap_is_no_proof_of_payment` |
| VoltView, Hannah | A second site merged into the totals without warning; no site or account on Hannah's tabs | Site and account on the first tab and Your bills; a several-accounts warning; the leak and other findings worked out per site | `test_second_site_is_named_and_kept_apart` |
| VoltView | A supplier letter was called "a water bill in a layout we haven't seen" | Marked "not a bill" | `test_supplier_letter_is_not_called_a_bill` |
| VoltView | A scanned payments page passed silently | Warning naming the page | `test_scanned_payments_page_is_flagged` |
| Hannah | The question was "Direct Debit or transfer?" but the dropdown said Approve / Hold / Query | Options: Pay now by transfer, On Direct Debit: don't pay, Query with supplier, Hold, Agree: nothing to do. The summary shows what she's marked to pay | |
| Hannah | The held bill didn't say it was past due | "(6 days past due)" in red on the first tab | |
| Hannah, bills checker | The bank check couldn't be done from the sheet: payment dates and amounts were inside sentences in folded rows | Paid on, Paid (£), Payment seen on and Ticked against bank columns on the first tab; Paid on and Paid (£) on Your bills | |
| Hannah | "Read the meter when the site closes" doesn't fit a hotel | Quietest two hours, with the meter serial | |
| Bills checker | Leak money assumed the water reaches the sewer | £480 to £791 a year: the lower figure if it's an underground pipe and the sewerage part is claimed back | |
| Hannah, bills checker | "Don't pay" on paid bills read like a dispute; "Month" was the usage month, not the bill date; due date and balance brought forward missing | "Nothing to pay"; "Usage month" plus "Issued"; due date, brought forward and payment columns on Bill details | |
| Hannah | Excel might not show the + to unfold the paid bills | The sheet now declares its outline depth and marks the folded group | |
| VoltView | Rotated or upside-down pages blamed on a missing page or a new layout; "72 bills missing" after a re-bill; the raw SDK error shown when the AI isn't set up | Names the turned page; treats a big jump in bill numbers as a new numbering run; plain message | |

## Second round: two code reviews of the parser and the API

Two more reviews tried to break the code itself rather than the spreadsheet: one followed the README from scratch and attacked every endpoint, the other attacked the parser with altered copies of the sample bills. Every finding below was reproduced before it was fixed, and each has a test in `tests/test_robustness.py` that rebuilds the awkward file from a real sample. On Hannah's 28 documents the output is unchanged, field for field.

| Problem | Fix |
|---|---|
| A damaged PDF crashed the request, or the whole batch, with HTTP 500 (40 of 169 corrupted copies of one bill) | Any failure while opening or reading a PDF rejects that file as `CORRUPT_PDF`. Each file in a batch is also parsed behind its own safety net (`PARSER_ERROR`), so one file can't stop the rest |
| A date the template couldn't read ("01 Sept 2026", "31 June 2026") crashed with HTTP 500 | "Sept" is read. Impossible dates hold the bill for review with the value named |
| A decimal meter reading ("83.5") crashed the batch summary | Usage is summed as exact decimals |
| A bill with no "Please pay" line crashed the summary | A missing amount to pay is a required field: the bill goes to query, not pay |
| An overpaid bill, with the credit carried to the next bill, was marked unpaid and held (or "pay now" for a bank-transfer account) | A later bill showing nothing owing, or a credit, settles the earlier one |
| Without its credit note, a cancelled bill was counted next to its replacement (+£1,152.89) | A replacement that names the bill it replaces cancels it, with a warning that the credit note hasn't arrived |
| A credit note for part of a bill cancelled the whole bill | A partial credit doesn't cancel. The bill stays counted and goes to query |
| An altered copy with the same totals, listed first, was counted and the real bill marked a duplicate | Copies only match if every line and reading matches. Otherwise both are held |
| Two bills saved in one PDF: the second was silently dropped | Held, naming the pages where each bill starts |
| Pages 2 and 3 swapped lost the payment evidence with no warning | The printed page numbers are checked |
| A bill held for review was also reported as "missing" | Held bills don't count as missing |
| PDFs locked against editing, but opening without a password, were rejected | Read normally. Only PDFs that need a password to open are refused |
| Some phone numbers, IBANs and bank account numbers survived the scrubbing before the AI step | UK numbers in every common layout, IBANs with or without spaces, and bank details introduced as "sort" or "pay to" are removed. Bill and account numbers still survive |
| A filename such as `=HYPERLINK(...)` became a live formula in the spreadsheet | Text from a document is always stored as text |
| `/v1/batches/xlsx` left every customer's workbook in the server's temp folder | Deleted as soon as it's sent |
| An upload was read whole into memory before the 20 MB check; no limit on files per batch | Read in chunks and refused as soon as it passes 20 MB; at most 200 files and 200 MB a batch |
| API key compared with `!=` | Constant-time comparison |

Still open: payments are de-duplicated by account, date and amount, so two genuine payments of the same amount on the same day would count as one. That leaves a bill held, never wrongly paid.

## Third round: a simpler spreadsheet

The spreadsheet had ten tabs: five for Hannah and five grey evidence tabs. That's too much for a finance team checking a bank statement. It now has three. **Summary** says what needs you, what we found and the totals. **Bills** has one row per document, oldest first, with a one-word status and a yellow "Found on bank statement" column. **Checks** has one row per document with its result. Charge lines, meter readings, the monthly table and the usage chart are dropped from the spreadsheet; they're still in the JSON and on the dashboard. The totals are still formulas that survive sorting and new rows (`test_spreadsheet_summary_survives_sorting_and_new_rows`).

## Not changed

- The links to the bills only work when the spreadsheet sits next to its Bills folder (the zip keeps them together). Opening it from inside the zip or an email preview breaks them. Hosting the bills would fix this.
- Energy bills are still out of scope.
