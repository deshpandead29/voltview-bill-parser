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

## Not changed

- The links to the bills only work when the spreadsheet sits next to its Bills folder (the zip keeps them together). Opening it from inside the zip or an email preview breaks them. Hosting the bills would fix this.
- Energy bills are still out of scope.
