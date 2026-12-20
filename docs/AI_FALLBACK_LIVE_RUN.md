# AI fallback: live run

Run on 20 December 2026 against the Claude API (model `claude-sonnet-5-5`), using `scripts/live_ai_run.py` (full output in `docs/ai_fallback_live_run.json`). Each bill's text was sent with bank details, emails and phone numbers removed.

| Bill | Time | AI vs fixed rules | Checks on the AI output |
|---|---|---|---|
| Heron Water test bill (an unfamiliar layout: two meters, a surface water charge) | ~11 s | No fixed rules exist for this layout. Every line, reading and total was read correctly | All passed |
| Unicorn, Aug 2026 (the £485.49 line that should be £477.09) | ~11 s | Matched on all 8 compared fields | The AI copied £485.49 as printed and didn't "fix" it. The checks flagged it, exactly as on the fixed-rules path |
| Unicorn, Mar 2025 credit note | ~11 s | Matched, including which bill it cancels | All passed |
| Unicorn, Mar 2025 replacement bill | ~10 s | Matched, including which bill it replaces | All passed |

## What the live run found that the recorded-answer test didn't

1. **The first call failed.** The API limits how many fields in a fixed output format can be optional (16), and the schema had 18. Fix: "not printed" is now an empty string instead of null.
2. **False alarms on the unfamiliar layout.** Heron bills print no separate water and wastewater subtotals, and the checks treated "not printed" as £0. Fix: those checks only run when the layout prints the subtotal.
3. **A gap the test suite then exposed.** Without subtotals, a wrong line amount wasn't being flagged, because line checks only ran inside the subtotal check. Fix: every line is now checked on its own, and the flag says whether the bill's total used the printed or the correct figure.

Speed and cost: about 10 seconds a bill, against about 0.15 seconds on the fixed-rules path. That's why a supplier that sends bills regularly should get its own fixed rules.
