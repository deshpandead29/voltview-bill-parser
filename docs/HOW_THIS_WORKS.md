# How VoltView handles your water bills

*A one-page guide for Cloudberry's utilities and finance teams*

## What you do

1. Forward or upload your bills as they arrive, in any order. Credit notes and statements can go in too.
2. Open the spreadsheet we send back. The first tab, **To approve**, shows only the bills that need you. Everything already paid or cancelled is folded away underneath.
3. Fill in the yellow column (Approve, Hold or Query) and pass it to Finance.

The spreadsheet has four tabs for you (To approve, Worth a look, Your bills, Usage trend). The grey tabs after them are the evidence, for whoever checks our work.

## What we do with each bill

**We read it.** Known supplier layouts are read by fixed rules, and nothing leaves our systems. A layout we haven't seen before goes to a person, or to an AI reader under a no-training contract with your bank details removed. A scanned bill is sent as images, which can't be blanked out, and we mark those bills so you know.

**We check it against itself**, with 17 checks per bill:

- every line's quantity × rate equals its amount
- the lines add up to the page totals
- page 1 agrees with the detail page
- closing minus opening meter readings equals the water charged
- sewerage is charged at the right share of water used
- the standing charge covers the right number of days
- the amount due equals this bill plus anything brought forward

**We check it against your other bills:**

- the same bill sent twice
- credit notes matched to the bill they cancel
- gaps or overlaps between billing periods
- meter readings that should carry on from one bill to the next
- missing bill numbers

**We work out whether it's been paid.** Bills don't say "paid". A payment shows up on the account page of the *next* bill, so we match each payment to its bill and tell you where we saw it. The newest bill can't show its payment yet, so we ask you rather than guess.

## What we never do

- **Change a number.** If a bill contradicts itself, we show both figures and say which one you were actually charged.
- **Pay anything.** You approve every payment.
- **Tell you to pay** a bill we can't prove is unpaid. It goes on hold with one clear question.

## How to check our work

- **Open the bill.** Every row has an "Open" link to the PDF it came from, and says where we saw the payment, for example: "Payment of £899.92 on 15/03/2025 shown on bill 20010472005 page 3".
- **Compare with your own records.** Check the "Already paid" bills against your bank statement or finance system. That proves our "paid" list with your records, not ours.
- **Look at the evidence tabs.** The grey **All checks** tab lists every check on every bill and whether it passed. Every charge, reading and total in the data record says which page it came from.

## Building trust, step by step

| When | Your team | Us |
|---|---|---|
| Month 1 | Keeps entering bills as now | We run alongside you and send a list of every place your sheet and ours differ |
| Months 2–3 | Stops typing. Reviews only the flagged bills, plus a random 10% | We send the spreadsheet each month |
| Month 4 onwards | Reviews flagged bills plus a 10% sample | We send a monthly accuracy note |

**Automatic step back:** if we ever suggest paying a bill that was already paid, miss a credit, or miss a bill, we go straight back to month-1 checking until the cause is fixed. We'll tell you the same day.

## What it doesn't cover yet

- other suppliers' bill layouts: read by the AI reader and checked the same way, with a person signing them off (see `REAL_BILLS_TEST.md`)
- gas and electricity bills
- energy bills

We'll add these in the order that covers most of your spend first.
