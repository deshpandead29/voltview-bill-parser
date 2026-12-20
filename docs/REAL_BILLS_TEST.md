# Test on real bills from other suppliers

The parser was built on 28 fictional Unicorn Water bills. To see how it copes with what VoltView would actually receive, it was run on 13 bills from six other suppliers: five real Wave water bills and four real TotalEnergies and Corona energy invoices (all published, redacted, under Freedom of Information), plus four sample bills the suppliers publish themselves.

The bills themselves aren't in this repo. Sources are listed at the end.

## Result, without the AI reader

| Bill | What it is | Text layer | Result |
|---|---|---|---|
| W1 Water Plus (supplier sample) | Water, metered | Yes | Held: new water layout |
| W2 United Utilities (supplier sample) | Water, metered | Yes | Held: new water layout |
| W3 Wave, real, 3 pages | Water, £4,838.82 | None (scan) | Refused: scan |
| W4 Wave, real, 2 pages | Water, £15,023.51 | None (scan) | Refused: scan |
| W5 Wave, real, 20 pages | Water, £369,992.35 | 3 of 20 pages | Held: part-scanned |
| W6 Wave, real, 3 pages | Water, £4,899.48 | Pages 2–3 only | Held: part-scanned |
| W7 Wave, real, 2 pages | Water, £136,566.80 | Page 2 only | Held: part-scanned |
| G1 TotalEnergies gas, real | Gas | Yes | Set aside: energy bill |
| G2 TotalEnergies gas, real | Gas | None (scan) | Refused: scan |
| G3 TotalEnergies gas, real | Gas | Yes | Set aside: energy bill |
| E1 Corona electricity, real | Electricity | None (scan) | Refused: scan |
| E2 EDF mid-market (supplier sample) | Electricity | Yes | Set aside: energy bill |
| E3 EDF large business (supplier sample) | Electricity | Yes | Set aside: energy bill |

Nothing was read wrongly and nothing was counted. Every bill was held, refused or set aside with a reason. That's the right behaviour for a rules-only reader that knows one layout, but it means it read none of them.

## What the test found, and what was fixed

1. **Real bills are often scans.** 9 of the 13 have at least one page with no text (the FOI copies were flattened when redacted, and that's common for bills that pass through a scanner or a portal). The AI reader only read text, so it couldn't help. Fixed: a bill with any scanned page now goes to the AI as the PDF itself, so it reads the page images. It's marked `READ_FROM_SCAN`, because bank details on an image can't be blanked out before sending.
2. **Part-scanned bills were the dangerous case.** On W6 and W7 the front page (total, due date, amount to pay) is the scan and the back pages are text. The old AI path would have read the back pages only and been asked for a total that wasn't in what it saw. Fixed: if any page is a scan, the AI gets the whole PDF; with AI off the bill is held as `PARTLY_SCANNED`.
3. **Gas bills weren't recognised as energy.** The check was "mentions kWh and not m³", and gas bills print both. They were reported as "we couldn't tell what this is". Fixed: it looks for energy-only terms (MPRN, MPAN, calorific value, Climate Change Levy, p/kWh) as whole words. The first attempt matched "mpan" inside "company" and called the water bills energy bills; the rerun caught it.
4. **Energy is out of scope.** 6 of 13 are gas or electricity, which is VoltView's main business. The checks (unit × rate, standing days, VAT) carry over, but energy bills add MPANs, day/night registers, Climate Change Levy and pass-through charges. That's the next template family, not a tweak.

4 tests cover these cases.

## With the AI reader

Run on the 7 water bills (energy bills are out of scope). Every figure below was checked by hand against the bill pages.

| Bill | AI read | Checks said | Verdict |
|---|---|---|---|
| W3 Wave A (scan) | Bill 14732239, 27 Jan–26 Feb 2025, £2,421.32 this period, £2,417.50 brought forward, £4,838.82 balance, due 29 March | Account number missing (it's redacted); water charged on 631 m³ but meters show 635 m³ | All figures correct. The 4 m³ is a second meter that wasn't charged: a fair question for the supplier |
| W4 Wave B (scan) | Bill 14733460, £9,481.19 this period, £5,542.32 overdue, £15,023.51 balance, due 19 March | Account number missing (redacted) | All figures correct |
| W6 Wave D (front page scanned) | Bill 14621910, credit of £399,240.34 against £404,139.82 brought forward, £4,899.48 balance | Held: no billing period | Correct. It's a re-bill credit with no period printed ("From to for"), so holding it is right |
| W7 Wave E (front page scanned) | Bill 14796532, credit of £233,425.55, £136,566.80 balance, due 29 March | Held: no billing period | Correct, same kind of adjustment. Its £369,992.35 brought forward is W5's total, so the chain links up |
| W1 Water Plus (sample) | Totals right (£680.41; water £426.77; used water £253.64) but period wrong (it said a year; the bill says April 2017) and some lines missed | 6 line errors, totals don't reconcile, readings don't cover the period | Bad read, caught. Nothing would have been counted |
| W2 United Utilities (sample) | "Not a bill" | Held | Fair: it's an annotated guide, not a bill |
| W5 Wave C (20 pages) | Answer cut off: too many lines for one read | Held: AI couldn't read it | Needs splitting into chunks (next step) |

Four of five real bills were read correctly on every figure checked, including three that were scans. The two bad outcomes (W1, W5) were both held, not counted.

The first run also turned up bugs on our side, all fixed with tests (28 now):

- a fixed charge with no quantity crashed the run; now the line is marked "couldn't recalculate" and still counts towards the total check
- an over-long answer crashed the run; now the bill is held with `AI_READ_FAILED` and the batch carries on
- two false alarms on Wave bills: sewerage on 95% of water when the % isn't printed, and trade effluent printed as its own page-1 line
- unit rates printed in pence (Water Plus) were treated as pounds, so 119 m³ × 155.86 looked like £18,547. The AI now says which unit the rate is in, and pence are converted exactly before checking. This one is covered by a test but hasn't been rerun live

About 15 seconds per scanned bill.

## Sources

- Water Plus, "Your bill explained" (measured): water-plus.co.uk/media/clbev5gp/water-plus-bill-explanation-st-measured.pdf
- United Utilities, measured bill explainer: corporate.unitedutilities.com/globalassets/documents/pdf/10589b-measured-bill-explainer.pdf
- University of East Anglia, FOI 25-088, appendices A (Corona electricity), B (TotalEnergies gas), C (Wave water), redacted: assets.uea.ac.uk
- EDF, mid-market and large business bill guides: edfenergy.com
