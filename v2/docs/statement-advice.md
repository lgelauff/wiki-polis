# Statement advice

## Participant review on Submit

The editor requests each available check in parallel on Submit for new statements
and rewordings. Turning off statement checks skips the requests. A missing preference,
a timeout or a failed check cannot prevent a submission. The review shows all completed
findings together. A writer can keep editing, submit the original, or use, edit or
dismiss a suggested copy. Using a copy returns to the editor for a fresh review.

| Check | Languages | When it offers advice |
|---|---|---|
| Question | All | A final question mark, including one inside closing quotes. |
| Framing | English, Dutch, French | A recognizable reply or opinion wrapper in the consultation language. First-person experience alone gives no tip. |
| Contact details | All | An email address, handle or likely telephone number. |
| Topic | English, Dutch, French | An explicit personal name after a recognized title or introduction, or a narrow pattern attributing character or motives. |
| Similarity | All, when configured | A close match among [eligible statements](ref_rate-limits.md#draft-checks). |

For mixed contact and name matches, a single suggested copy omits all recognized
details. The rules can miss details and leave awkward wording. Authors should check the
copy themselves. Capitalization alone never identifies someone. There is no generated
rewrite, model request or third-party draft processing. The app stores no review
payload and does not log the draft or exception messages.

The participant checks for a label, multiple claims, neutrality, specificity and title
remain paused. After a successful submission the server records the matched check
names with the consultation and statement IDs. English rules look for evidence such
as two claims joined by a semicolon, distinguish literal terms such as “broken links”,
and allow a quantity with a concrete object such as “more admins”. The label check uses
known wrappers in English, Dutch and French, preserving conditions in parentheses.

## Organizer seed review

The single seed and bulk import forms send `review: true` on their first request. The existing moderator endpoints run `statement_advisor.advise` on English drafts after text validation. For imports the advisor sees only the rows that would be added, after the formula-prefix and duplicate checks.

A finding returns HTTP 200 with a one-based input row and rule names in `data.advice`. No statement has been added. The author can edit and resubmit or send the same text with `review: false`. An unflagged request proceeds immediately. Existing API clients that omit the option also proceed immediately. Advice never changes the draft and an advisor failure does not stop submission. Required validation and access rules still apply. The checks run locally. Logs contain no draft text.

Participant checks have their own language and availability rules in `services/statement_checks.py`. Enabling organizer advice leaves those choices intact.

## First calibration of the seed advisor

The [AI knowledge loop verification report, section 1](../../docs/research/statement-sets-ai-knowledge-loop/98-verification.md) records the first run on 110 statements. Five were flagged. The authors revised two, an overstatement about returning nothing (A-11) and a proposal bundling two kinds of data (C-08).

Three flags were false positives from the scope vocabulary. The authors retained all three statements.

| Statement | Meaning worth keeping | Narrowing in the scope check |
|---|---|---|
| C-11 | A uniform reuse rule for every developer was the policy under debate. | Allow “the same … to every” and similar uniform rules. |
| D-05 | “Any AI interface Wikimedia builds” meant whichever interface gets built. | Allow an initial “any” subject in a short proposal with a modal verb. |
| D-11 | The trade-off applied even when readers never visited Wikipedia. | Allow “never” in an explicit “even if” or “even when” condition. |

The rules recognize limited English patterns. Each exception applies to the matched word alone. Other absolute claims in the same statement can still trigger advice. This sample measures the first pass only and does not establish accuracy on new consultations.

## Reviewing paused checks locally

From `v2`, run `python -m tools.compare_title_rules` with JSON lines on standard
input. Each record contains `language`, `text`, and optionally a boolean
`logged_title`. On the 18 authored examples in `tests/test_statement_advisor.py`,
the old rule flagged all 18. The current rule flags the eight titles and leaves the
ten ordinary claims alone. This is a regression check on those examples only.

To compare all five paused rules, use `python -m tools.compare_title_rules --paused`
with `language`, `text` and the logged `would_notice` list of rule names. Use `[]`
for a logged dash. Skip missing log entries and cases where the original submitted
wording cannot be recovered. The tool reports agreement and disagreement counts
per rule, skipping unsupported languages. It cannot change which checks are active.

Only an authorized operator working locally with submitted statements and their
matching log entries can perform a historical comparison. Remove identifiers before
supplying records. Keep participant text out of shell arguments, commits and reports.
Changes in flag counts alone do not measure correctness. The participant rules remain
paused until the owner reviews false positives and missed cases.

## Offline form trial

`python -m tools.statement_form_trial` takes no draft input. It routes 14 authored
examples in English, Dutch and French. Six get a direct rule tip. The rest illustrate
the positive model question with uncertain verb cues as context. For a local check
of recorded answers, pipe a JSON object such as `{"en3":"yes","nl3":"unsure"}`
to `python -m tools.statement_form_trial --answers`. The output separates yes, no,
unsure, and missing or unusable answers. Only a clear “no” would warrant a tip.
The trial makes no requests, changes no participant behavior and provides no
evidence of model accuracy.
