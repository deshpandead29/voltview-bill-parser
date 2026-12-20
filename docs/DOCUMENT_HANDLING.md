# What happens to each kind of document

| What we're sent | Today | Tested | Next step |
|---|---|---|---|
| Unicorn Water bill | Read in full by the template and checked | Yes, 24 bills | |
| Unicorn credit note and replacement bill | Linked to each other. The cancelled bill is excluded from totals | Yes, 2 pairs | |
| A bill that contradicts itself | Kept as printed and flagged, with the figure actually charged | Yes, 2 bills | |
| The same file twice, under a different name | Spotted by its content hash and counted once | Yes | |
| The same bill re-downloaded or re-saved (different bytes) | Spotted by supplier, account, number, dates and amounts; counted once | Yes | |
| Two files with one bill number but different amounts | Neither counted until the supplier confirms the real one | Yes | |
| Page 1 total doesn't match the charges behind it | Query with supplier, money at stake shown, kept on the first tab even if paid | Yes | |
| A bill for a second site or account | Counted, flagged as a second account, Site column on every tab, findings per site | Yes | Totals per site |
| A letter or notice from the supplier | Not counted. Marked "not a bill" | Yes | |
| One page of a known bill is a scan | Read from the other pages, with a warning naming the page | Yes | |
| Bill with a page missing | Needs review: "couldn't find page 4" | Yes | |
| Password-protected PDF | Rejected: asks for an unlocked copy | Yes | |
| Scan or phone photo | With the AI reader on: read from the page images and marked. Without it: refused, or held if part-scanned | Yes, real Wave bills | |
| Not a PDF | Rejected | Yes | Accept images once OCR exists |
| Another water retailer's bill | AI fallback if enabled, otherwise needs review. Never guessed | Routing yes; AI path with a recorded answer only | Add a template once a supplier sends 5 or more bills a month |
| Statement of account | Not counted. Marked "not a bill" | Yes | Use it to reconcile payments |
| Electricity or gas bill | Not counted. Marked as an energy bill | Yes | Energy templates (kWh, day/night, levies) |
| Two meters on one bill | Schema supports it. Volumes are checked in total | AI path, recorded answer | Template per supplier |
| Catch-up bill covering several months | Stored with its real period. Gap and overlap checks run against neighbouring bills | No | Spread it across months in the Monthly view |
| Price change partway through a period | Each line is checked on its own rate, so a split works | No | |
| Meter replaced, or reading rolls over | Flagged as a read chain break or meter change, never silently joined | No | |
| Surface water drainage, trade effluent | Schema has `area_based` and `trade_effluent` charge types. If the template misses a line, the lines stop adding up to the bill total and it goes to review | No | Add to templates as we meet them |
| Welsh bilingual or Scottish bill | Unknown layout, goes to the AI fallback or review | No | Template per supplier |
| Credit note arriving before its bill | Flagged "cancels a bill we haven't received" and resolved when the bill arrives | No | |
| A batch with bills missing (e.g. a catch-up from a shared inbox) | Gaps in bill numbers and billing periods are flagged. A bill whose payment we can't see is held, or marked settled if a later bill shows nothing owing | Yes (the 9-document manual-run batch) | |
| The newest bill, with no later bill yet to show its payment | Held with one question (Direct Debit?) unless the account's payment method is set | Yes | Read payment confirmations from Finance or the bank |
