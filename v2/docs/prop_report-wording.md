# Report wording review

> **Proposal for review by Lodewijk** · [#701](https://github.com/lgelauff/wiki-polis/issues/701). Approval is pending. This is the side-by-side copy list for the pull request.

The English text before the folds comes from the parent of `0d21330c`. The proposed text comes from [the catalogue](../i18n/en.json) and includes private [#730](https://github.com/lgelauff/wiki-polis/issues/730) labels. Parameters and plural forms stay visible so reviewers can check what numbers mean. A dash means no text at that stage.

Keep results, the minimum base and short reading cues in view. Put examples, methods, sources and long privacy explanations behind labelled disclosures. The final HTML download opens all disclosures on a copy. Both report screens open them for printing, then restore the reader’s choices. The preliminary screen covers only the informed round. Group membership has no personal comparison under [the access rules](../spec_results-access.md).

For review, check the denominator in each rule, the distinction between bands and rounded figures, and the warning before someone shares a personal copy. The tables include the changed messages and the surrounding explanatory copy that stays visible. Result values, navigation controls and section titles without explanatory content stay as they are.

## Preliminary results and shared response rules

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `conv-preliminary-results-intro` | Shorten | `These preliminary results show only the informed-vote round; they do not compare rounds.` | `These results cover only the informed vote.` |
| `conv-preliminary-methodology` | Fold | `Figures based on fewer than 10 responses are withheld. Percentages are shown in ranges of ten points.` | `Percentages appear in ranges of ten percentage points. Bars use the midpoint of each range.` |
| `conv-p6-counts-unavailable` | Keep | `Detailed counts are not available right now.` | `Detailed counts are not available right now.` |
| `conv-preliminary-no-votes` | Keep | `No informed-vote results are available yet.` | `No informed-vote results are available yet.` |
| `report-divisive-intro` | Keep | `Statements where agree and disagree were most evenly split.` | `Statements where agree and disagree were most evenly split.` |
| `report-clear-majority-rule` | Shorten | `Statements that at least two thirds of the responses agreed with, then statements that at least two thirds disagreed with. Every response counts, including no opinion.` | `At least $1 agree or at least $1 disagree, counting all responses including no opinion.` (70% everywhere) |
| `report-clear-majority-rule-banded` | Shorten | `Statements that at least $1 of the responses agreed with, then statements that at least $1 disagreed with. Every response counts, including no opinion.` | `At least $1 agree or at least $1 disagree, counting all responses including no opinion.` |
| `report-response-floor` | Add | — | `Opinion figures require at least $1 {{PLURAL:$1\|response\|responses}}.` |
| `results-tally-few` | Keep | `fewer than $1 {{PLURAL:$1\|response\|responses}}` | `fewer than $1 {{PLURAL:$1\|response\|responses}}` |

## Response cards and personal results

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `report-hl-foot` | Shorten | `Each point is a fixed sentence filled in from the numbers; no text is written by a model.` | `These highlights use fixed sentences filled in from the figures. No AI writes them.` |
| `report-split-rule` | Shorten | `Agree and disagree most evenly balanced, based on the last round. Both are at least a quarter of the responses.` | `In these close splits, at least a quarter agreed and at least a quarter disagreed in the last round.` |
| `report-changed-intro` | Shorten | `The cards above show both rounds; here, per featured statement, how many of the people who responded in both rounds gave a different response, and which way.` | `For each statement, see how people who answered in both rounds changed their responses.` |
| `report-changed-too-few-title` | Keep | `Fewer than $1 people responded in both rounds.` | `Fewer than $1 people responded in both rounds.` |
| `report-own-note` | Add | — | `This copy can show your contributions and responses. Highlighted numbers are yours. Choose the anonymous version before sharing.` |
| `report-own-argument` | Add | — | `Your argument` |
| `report-own-statement` | Add | — | `Your statement` |
| `report-own-response` | Add | — | `Your response` |
| `report-changed-you` | Clarify | `You: $1, then $2.` | `You moved from “$1” to “$2”.` |
| `report-kept-you` | Add | — | `You answered “$1” in both rounds.` |
| `report-corrected-note` | Keep | `<strong>Corrected after the first round.</strong> The organizers fixed spelling or grammar in this statement. The responses to the original wording count for this version.` | `<strong>Corrected after the first round.</strong> The organizers fixed spelling or grammar in this statement. The responses to the original wording count for this version.` |
| `report-landed-heading` | Remove | `Where did you land?` | — |
| `report-landed-body` | Remove | `This comparison is not ready yet. It will show how your informed opinion compares with each opinion group, and where your views sit among everyone else's.` | — |

## Support line and comparison grid

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `results-lens-support-intro` | Shorten | `Each mark is one featured statement, placed by the share of responses that agreed in the informed opinion round. Statements with about the same support are stacked. Select a mark to read the statement and its figures.` | `Each mark shows agreement with one statement in the informed vote, with similar shares stacked. Select a mark for details.` |
| `results-lens-count-note` | Shorten | `The number in a mark is how many responses the statement received.` | `Numbers inside marks count responses.` |
| `results-lens-own-legend` | Keep | `The colour and outline of a mark show your own answer:` | `The colour and outline of a mark show your own answer:` |
| `results-lens-withheld` | Shorten | `{{PLURAL:$1\|One statement is\|$1 statements are}} not on the line, because {{PLURAL:$1\|it has\|they have}} fewer than $2 {{PLURAL:$2\|response\|responses}}.` | `{{PLURAL:$1\|One statement omitted\|$1 statements omitted}} with fewer than $2 {{PLURAL:$2\|response\|responses}}.` |
| `results-lens-pairs-intro` | Shorten | `Choose two statements to see which share of participants gave each combination of answers in the informed opinion round.` | `Choose two statements to compare responses in the informed vote.` |
| `results-lens-pairs-own-unmarked` | Shorten | `Your own answers are marked in the table when you answered both statements. An answer of no opinion shows only when no opinion is included.` | `Your answers appear if you answered both statements. To see a pass, select “Include no opinion”.` |
| `results-lens-pair-base-grid` | Keep | `Counted here: everyone who answered both statements ($1).` | `Counted here: everyone who answered both statements ($1).` |
| `results-lens-pair-base-quadrants` | Keep | `Counted here: everyone who agreed or disagreed with both statements ($1).` | `Counted here: everyone who agreed or disagreed with both statements ($1).` |
| `report-landscape-pair-intro` | Shorten | `Each person who agreed or disagreed with both statements falls into one of four boxes; darker boxes hold more people. Even boxes mean the two statements split people independently; one large diagonal means the people who agree with one tend to disagree with the other.` | `Darker boxes show more people. If the two boxes for opposite answers stand out, people who agreed with one statement tended to disagree with the other.` |

## Arguments, groups and edits

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `report-arguments-intro` | Shorten | `What participants wrote for and against each featured statement. On each side the arguments other participants rated most helpful come first.` | `For each statement, the arguments participants rated most helpful appear first on each side.` |
| `report-argmap-placeholder` | Shorten | `This summary is not ready yet. It will show how many arguments were submitted for each statement, which arguments in favour and against got the most support, and how many people took part in rating arguments.` | `The summary of arguments and their ratings is not ready yet.` |
| `report-groups-experimental-note` | Shorten | `Experimental: the way people are grouped has not yet been thoroughly checked. Read these groups as a first indication, not as a finding.` | `Treat these groups as tentative because the method has not been fully tested.` |
| `report-groups-intro` | Shorten | `Each group is a cluster of participants who answered in similar ways in the informed opinion round. The clusters come from PCA and k-means clustering run on the results of that round. The statements listed here were the most typical of each group.` | `Each group brings together people with similar responses. The statements below best distinguish each group.` |
| `report-group-no-positions` | Add | — | `No distinguishing statements are available for this group.` |
| `report-group-below-floor` | Keep | `fewer than 10 people` | `fewer than 10 people` |
| `report-families-intro` | Shorten | `Every family starts with an original submission and holds the wordings based on it. Each wording is its own statement with its own count.` | `A family groups an original statement with its edits. Each wording has its own results.` |
| `report-edits-marks` | Shorten | `▲ next to a percentage in a family: the edit got clearly more agreement than the wording it came from; ▼ clearly less. Only the people who responded to both wordings are compared, and only when there are at least $1 of them.` | `▲ means clearly more agreement with the edit and ▼ clearly less. We compare only people who answered both wordings, with a minimum of $1 people.` |
| `report-edits-intro` | Shorten | `An edit is compared with the wording it came from, among the people who responded to both. Later wordings were shown to fewer people, so for most edits too few people responded to both to tell. An edit that is not counted here may still have changed support.` | `Fewer people saw later wordings, so some edits may have changed support without enough responses to tell.` |
| `report-families-up` | Keep | `Clearly more agreement than the wording it came from, among the people who responded to both` | `Clearly more agreement than the wording it came from, among the people who responded to both` |
| `report-families-down` | Keep | `Clearly less agreement than the wording it came from, among the people who responded to both` | `Clearly less agreement than the wording it came from, among the people who responded to both` |

## Questions and privacy

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `report-meta-intro` | Split into the privacy note and heading | `These statements ask about the participants, not about the topic. They were asked in the Explore round only and are not part of the other results.` | — |
| `report-meta-excluded` | Add | — | `The report shows $1 {{PLURAL:$1\|Explore question\|Explore questions}} about participants separately and leaves {{PLURAL:$1\|it\|them}} out of the topic results.` |
| `report-meta-by-group-intro` | Shorten | `Only organizers and site admins see this section. The groups are the opinion groups found in the Explore round. A count from 1 to 4 is shown as “fewer than 5”. Some other counts are withheld, so that the small ones cannot be worked out.` | `Only organizers and site admins can see these answers by Explore opinion group.` |
| `report-meta-by-group-withheld` | Shorten | `The answers per opinion group are withheld to protect the privacy of participants.` | `Group answers withheld for privacy.` |
| `report-meta-privacy-heading` | Label the fold | — | `Why some counts are hidden` |
| `report-meta-privacy-rule` | Fold | — | `Small positive counts appear as “$1”. We hide other counts when they would reveal a small count.` |
| `report-meta-cell-withheld` | Keep | `withheld` | `withheld` |

## Reading guide and examples

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `report-howto-corrected` | Shorten | `A letter after a statement's number, as in #14a, marks a statement the organizers corrected between the rounds. Its card shows the removed words struck through and the added words underlined.` | `A letter after the number (such as #14a) marks a correction. The card strikes out removed words and underlines additions.` |
| `report-example-card-body` | Fold | `One bar per round the statement was in, marked with that round’s symbol when there were two rounds. Each bar shows the responses: agree, no opinion (grey) and disagree. Inside the bar only the larger of agree and disagree is labelled; the line under it gives all three and how many responded.` | `Each bar shows one round, with its symbol when there are two rounds. The bar labels the larger share of agree or disagree, and the line below gives all three shares, including no opinion.` |
| `report-example-card-number` | Fold | `The pill (#14) is the statement's number, the same number organizers see.` | `The number (such as #14) matches the organizers’ statement number.` |
| `report-example-card-shift` | Fold | `A number at the right, such as +18, is the change in agree between the rounds among the people who responded in both. It appears only where at least $1 people did and the change is significant.` | `A shift of +18 means agreement rose by 18 percentage points among at least $1 people who answered both rounds.` |
| `report-example-flow-body` | Fold | `Two pills, one per round, split by response: agree at the top, disagree at the bottom, no opinion in between. Bands show only the people who changed their response, in the colour of the response they came from; people who kept their response are not drawn. Point at a band for its number; moves of fewer than $1 people show as “fewer than $1”. Grey pills with “Not enough information”: fewer than $2 people responded in both rounds.` | `Each column shows agree, no opinion and disagree from top to bottom. Bands trace changes in the colour of the first response. Point at a band for its count, shown as “fewer than $1” for small moves. Grey columns mean fewer than $2 people answered both rounds.` |
| `report-example-table-body` | Fold | `The header says what the numbers are, such as % agree. With two rounds, each column is headed by its round’s symbol; with one round there is no symbol. “—” means the statement was not in that round.` | `Round symbols distinguish columns when there are two rounds. A dash (—) means the statement was absent from that round.` |

## Method, sources and participation

| Message | Decision | Before | Proposed |
|---|---|---|---|
| `report-method-final-explore` | Keep | `This report uses the tallies and moderation exclusions from the Explore round.` | `This report uses the tallies and moderation exclusions from the Explore round.` |
| `output-report-method` | Keep | `The report uses the tallies from the informed opinion round as they stood at publication. Moderation exclusions are frozen at the same moment, so later cleanup cannot change the report.` | `The report uses the tallies from the informed opinion round as they stood at publication. Moderation exclusions are frozen at the same moment, so later cleanup cannot change the report.` |
| `output-preliminary-results-method` | Keep | `The tallies come from the informed opinion round and are shown as a live, lighter preview before the final report is published.` | `The tallies come from the informed opinion round and are shown as a live, lighter preview before the final report is published.` |
| `report-method-preview` | Shorten | `This preview is visible only to site admins and the organizers of this consultation. These are intermediate results: they use the current tallies from the informed opinion round and the current moderation decisions, which can still change. The published report can differ from this preview.` | `This preview uses the current informed vote and moderation decisions.` |
| `report-method-preview-explore` | Shorten | `This preview is visible only to site admins and the organizers of this consultation. These are intermediate results: they use the current tallies from the Explore round, the arguments written so far and the current moderation decisions, which can still change. The informed opinion round has not taken place yet. The published report can differ from this preview.` | `This preview uses Explore responses, arguments and current moderation decisions. The informed vote is still to come.` |
| `report-method-preview-partial` | Shorten | `This preview is visible only to site admins and the organizers of this consultation. These are intermediate results: they use the current tallies of the rounds that have results so far and the current moderation decisions, which can still change. The published report can differ from this preview.` | `This preview uses current moderation decisions and the results available so far.` |
| `report-participation-unavailable` | Keep | `Detailed response counts are not available. The results database cannot be reached.` | `Detailed response counts are not available. The results database cannot be reached.` |
| `report-moderation-applied` | Keep | `Moderation applied:` | `Moderation applied:` |
| `report-moderation-stmts` | Keep | `$1 {{PLURAL:$1\|statement\|statements}} excluded` | `$1 {{PLURAL:$1\|statement\|statements}} excluded` |
| `report-moderation-parts` | Keep | `· $1 {{PLURAL:$1\|participant\|participants}} excluded` | `$1 {{PLURAL:$1\|participant\|participants}} removed from the results.` |
| `report-timeline-unpublished-title` | Keep | `$1 more {{PLURAL:$1\|statement was\|statements were}} not published after moderation` | `$1 more {{PLURAL:$1\|statement was\|statements were}} not published after moderation` |
| `report-no-results` | Keep | `There are no informed opinion results for this consultation yet.` | `There are no informed opinion results for this consultation yet.` |
| `report-preview-group-sharing` | Keep | `Share these groups only if this preview is intended as the final report.` | `Share these groups only if this preview is intended as the final report.` |
| `report-informed-pending` | Keep | `The informed opinion round has not taken place yet.` | `The informed opinion round has not taken place yet.` |
| `report-methodology-aggregate-sources` | Fold | `Response totals use each participant’s latest response to each statement. Polis identifies opinion groups from patterns in responses. The report applies the consultation’s moderation exclusions.` | `After moderation, we count each participant’s latest response to each statement. Polis groups people by their response patterns.` |
| `report-methodology-clustering-body` | Fold | `Opinion groups come from the Polis algorithm. PCA reduces the participant × statement response matrix to two dimensions, and k-means clustering then groups participants whose responses are similar. The number of groups is chosen by silhouette score. The consensus and representative statements for each group are selected by the Polis math service.` | `Polis uses principal component analysis (PCA) to map responses onto two dimensions, then groups similar respondents with k-means. It chooses the number of groups by silhouette score and identifies consensus and representative statements.` |
| `report-methodology-delta-body` | Fold | `Individual change is the difference between one participant's response in the Explore round and their answer in the informed opinion round. It can only be measured for people who took part in both rounds. Extending that result to everyone who took part in Explore needs a statistical correction, because the people who came back for the informed opinion round are not a random selection.` | `We can measure individual changes only for people who answered in both rounds. Estimating changes for everyone in Explore requires a statistical adjustment because those who returned were not a random sample.` |
| `report-methodology-delta-placeholder` | Fold | `The method for the confidence intervals is still waiting on a literature review. This section will describe it once the approach is settled.` | `The method for calculating confidence intervals awaits a literature review.` |
| `report-methodology-disclosure` | Fold | `Opinion figures require at least 10 responses in the base being measured. We round percentages once to whole numbers and calculate shifts from the unrounded shares. The public report shows eligible percentages and shifts. The full report also shows eligible response counts and opinion groups.` | `We calculate shifts from exact shares before rounding percentages to whole numbers. The full report adds response counts and opinion groups to the public percentages and shifts.` |
| `report-methodology-live-counts` | Fold | `Participant counts appear in ranges before close and as exact totals after close. Admin views use exact totals.` | `Participant totals appear as ranges until the consultation closes. Admin views always show exact totals.` |
| `report-methodology-paired-changed` | Fold | `Changed: counts only people who responded to the statement in both rounds. Moves of fewer than $1 people are shown as “fewer than $1”.` | `Flows compare the same people across rounds and hide exact counts for moves of fewer than $1 people.` |
| `report-methodology-paired-shift` | Fold | `Shift: worked out only among the people who responded in both rounds (the same people the flows show), and shown only when at least $1 of them did and the change is significant: a paired test of agree against not agree, corrected for testing every statement (Holm, 5%).` | `A shift requires at least $1 people who answered both rounds and a significant change in agreement. We compare agree with all other responses in a paired test, applying the Holm correction across statements at 5%.` |
