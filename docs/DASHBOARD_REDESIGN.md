# Dashboard redesign: jobs to be done and design review (Leeward, Light depth)

## Context

The first dashboard for Cloudberry's water bills had 7 sections, 4 headline tiles, 5 findings cards and an 11-column table. Atharva judged it "very complicated". This note decides what to cut, using Leeward's jobs-to-be-done and design-review methods at Light depth.

**Evidence used, and its limits.** Three role-played reviews (Hannah, Priya and VoltView) ran every step on the earlier spreadsheet version. The current dashboard was also read against them. These reviews were AI role-play, not interviews with real customers, so everything below is a hypothesis to test on the call. It isn't a finding.

## Jobs to be done (hypotheses)

| Person | Job statement |
|---|---|
| Hannah, Head of Utilities | When this month's water bills arrive, I want to know in under a minute whether I need to do anything and whether money is at risk, so I can approve payment and get on with my day. |
| Priya, bills and payments | When I close the month, I want to match each bill to its payment on the bank statement quickly, so nothing is paid twice or missed. |

The two jobs share almost no screen space. Hannah needs one decision and one warning. Priya needs a checklist. The first version tried to serve both on one long page, so each of them had to wade through the other's material.

## Design review

The review covered three perspectives, as Light depth requires. One reviewer wrote all three, so they are one set of views under three headings, not independent opinions.

**Customer voice (Hannah and Priya).** Verdict: Red for Hannah, Yellow for Priya.
- The main numbers appeared three times: in the takeaway sentence, the tiles and the cards.
- The held bill's card had a 50-word explanation, a 40-word question and four buttons, and none of the buttons answered the question asked ("Direct Debit or bank transfer?").
- Five findings cards gave a £0 printing error the same weight as a £790-a-year leak.
- The 11-column table, with "Payment seen on" and "Checks 17 of 17", is evidence for a checker, not a view for a manager.
- Priya's columns were there, but sorted newest first. Bank statements run oldest first, and nothing showed how many payments were left to tick.

Checked against: the Hannah and Priya role-play reports (both asked for an answer that matches the question, a plain payment list and urgency on the front), and the current page.

**Engineering.** Verdict: Green.
- All the data already exists in the five sources. The redesign is a page rewrite only, with no parser change and no new figures.
- One new worked-out value is needed: how many payments have been ticked, from the ticks Priya saves.

Checked against: the dataset fields in bills.json and the page code.

**Devil's advocate.** Verdict: Yellow.
- Tabs could hide the leak from Priya, and the payment list from Hannah. Each tab therefore names the other in one line.
- Answering a question with buttons that then show an instruction ("Pay £1,278.72 now") could read as advice to pay. The instruction says what to do on the customer's own answer, and nothing is paid by the page.
- Cutting the findings could look like hiding problems. They move into one "other things we noticed" list, ordered by money, with nothing removed.

## What changes

| Keep | Cut or move |
|---|---|
| One status line: how many things need you | The four tiles (they repeated the takeaway) |
| The held bill as one question with two answers that match it ("We pay by Direct Debit" / "We pay by bank transfer"), each showing what to do next | The four generic decision buttons and the long explanation (one line of why remains, the full text behind "Why we're asking") |
| The leak: one sentence, one chart of extra litres a day, a three-step check | The two-line year-on-year chart (one bar per period, all about the same height, makes "steady" obvious) |
| Other findings as one short list, money first | Five full cards |
| A "Check payments" tab for Priya: oldest first, amount, date paid, Open, a tick, and "x of 23 ticked" | The 11-column table and its filter; cancelled bills and credit notes go in a folded list |
| Download the spreadsheet; Sources for every number | The three-step "check our work" box (folded into Priya's tab) |

## Decision Frame
- **Recommendation:** Rebuild the dashboard as two tabs: "What needs you" for Hannah (one decision, one warning, a short list) and "Check payments" for Priya (a tick-off list in bank order). Keep every figure and source as they are.
- **Trade-off:** Hannah no longer sees the bill-by-bill evidence on her first screen. It's one tab away, and in Sources. In return she can act in under a minute.
- **Confidence:** Medium. The jobs come from role-play reviews, not real users, but those reviews agreed on the problems.
- **Owner:** Atharva (proposed).
- **Decision Date:** 2026-12-20.
- **Revisit Trigger:** On the follow-up call, if VoltView, playing Hannah, can't say what she has to do within a minute, or asks where the bill list went.

## Unknowns and evidence gaps
- Whether the real Hannah approves payments herself or forwards them. That changes whether the payment tab is hers or Priya's.
- Whether Cloudberry's bank statement shows a Unicorn reference that could be matched automatically.
- No real-user timing. The "under a minute" target is a hypothesis to test on the call.

## Pass/Fail readiness
PASS for a prototype, if all of these hold: each person's job has its own view; every figure keeps its source; nothing found is removed, only moved; and the page reads at full width and at 400px. FAIL as evidence of usability until it's tried with a real customer.

## Recommended next artifact
None needed before Monday. After the call, a short `user-research-synthesis` of what VoltView, playing Hannah, did and said would show whether the two-tab split holds.
