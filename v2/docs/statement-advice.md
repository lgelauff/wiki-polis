# Seed statement advice

The single seed and bulk import forms send `review: true` on their first request. The existing moderator endpoints run `statement_advisor.advise` on English drafts after text validation. For imports the advisor sees only the rows that would be added, after the formula-prefix and duplicate checks.

A finding returns HTTP 200 with a one-based input row and rule names in `data.advice`. No statement has been added. The author can edit and resubmit or send the same text with `review: false`. An unflagged request proceeds immediately. Existing API clients that omit the option also proceed immediately. Advice never changes the draft and an advisor failure does not stop submission. Required validation and access rules still apply. The checks run locally. Logs contain no draft text.

Participant checks have their own language and availability rules in `services/statement_checks.py`. Enabling organizer advice leaves those choices intact.

## First calibration

The [AI knowledge loop verification report, section 1](../../docs/research/statement-sets-ai-knowledge-loop/98-verification.md) records the first run on 110 statements. Five were flagged. The authors revised two, an overstatement about returning nothing (A-11) and a proposal bundling two kinds of data (C-08).

Three flags were false positives from the scope vocabulary. The authors retained all three statements.

| Statement | Meaning worth keeping | Narrowing in the scope check |
|---|---|---|
| C-11 | A uniform reuse rule for every developer was the policy under debate. | Allow “the same … to every” and similar uniform rules. |
| D-05 | “Any AI interface Wikimedia builds” meant whichever interface gets built. | Allow an initial “any” subject in a short proposal with a modal verb. |
| D-11 | The trade-off applied even when readers never visited Wikipedia. | Allow “never” in an explicit “even if” or “even when” condition. |

The rules recognize limited English patterns. Each exception applies to the matched word alone. Other absolute claims in the same statement can still trigger advice. This sample measures the first pass only and does not establish accuracy on new consultations.
