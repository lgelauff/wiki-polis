# Results access and reporting

These rules apply to the wiki-polis pages and APIs in every consultation access mode. They record the decisions in [#568](https://github.com/lgelauff/wiki-polis/issues/568) and [#233](https://github.com/lgelauff/wiki-polis/issues/233), including the updates of 2026-12-01.

## Who can see results, and when

A joined participant has a participation record for the consultation. This applies to Wikimedia and single-consultation access-code accounts. Before close, the consultation's access checks still apply. Signed-out visitors and people who have signed in without joining get no results. Moderators, organizers and site admins have separate access in the admin views appropriate to their roles. Their roles alone grant no access to the participant results tabs before close.

Results visibility follows the consultation's `closed_at`, whether the viewer has joined, and whether the relevant round has ended. The server applies the same rules to pages, tab and output links, and API responses. The legacy Personal results and Full public results phase flags are workflow controls. Setting them in Advanced mode cannot release results early. Scheduled and manual phase changes follow the same rules.

| Surface | Before close | After close |
|---|---|---|
| Intermediate results (`/intermediate-results` API) | Joined participants, once Explore voting (phase 2) has ended, starting in phase 3. Opinion groups follow the Phase 2 publication rule below. | The intermediate-results tab and API are unavailable. |
| Preliminary results (`/results` API) | Joined participants, from the Report phase when informed voting (phase 6) has ended. The preliminary view covers the informed round alone. | The final report replaces the preliminary view. |
| Final report (`/c/<slug>/report`, `/results` API) | Unpublished. | Everyone can read the public report. Joined participants, organizers and site admins can read the full report. |
| About figures | Joined participants. Participant counts appear in ranges before close. | Joined participants retain the full About figures. Other viewers get only the exact participant count per round. The public view withholds consultation text that requires access. |
| Moderation log | Joined participants, and the consultation's moderators and organizers without joining. The About link can include the event count. | The consultation's moderators and organizers keep the same full log as before close; only entries whose participant or moderator account was deleted or disconnected are redacted. No account-deletion or disconnect path exists yet; when one is added, it must null that entry's pseudonym, actor and time for staff too. Everyone else can read the public log. It keeps the moderator's Wikimedia username and the order of events, uses “a participant” in place of each affected participant's pseudonym and omits event times. About shows the event count only to joined participants and to the consultation's moderators and organizers. |

Routes that skip informed voting have no informed-round figures. Their final report uses the rounds that were held. Pausing an open consultation does not publish its results. After a closed consultation is archived, it stays in the joined participant's list and the same audiences retain the same access to its results.

The public report includes eligible percentages and cross-round shifts. Statement-level counts and opinion groups are reserved for the full report and remain subject to the reporting rules below. The exact count of people who took part in both rounds belongs only in the full report after close, when it can be computed by matching the Polis user IDs across the two rounds. See [#230](https://github.com/lgelauff/wiki-polis/issues/230).

Results are aggregate. They contain no voter pseudonyms, individual votes or membership lists. A personal results view belongs only to the participant it describes.

## A participant's own answers

Decided in [#229](https://github.com/lgelauff/wiki-polis/issues/229) on 2026-12-10. From the Report phase on, the results mark a joined participant's own answers on the figures that participant may already see. The answers are read from the Polis database for that one request, by the participant's own subject for the consultation, and go into that response only: not into a cache shared between readers, the server-side session, a log, an audit entry or a stored report. A role alone gives no marks: an organizer or moderator who did not join, the site-admin preview and signed-out readers see the same figures without them. When the answers cannot be read, the results show without marks. While the report leaves any participant out of its figures (moderation), nobody gets marks: the app cannot tell from the excluded Polis participant numbers whether the reader is one of them, and a mark would sit on figures that do not count them. Opinion groups are not part of this view.

## Tables that cross two answers

Decided in [#229](https://github.com/lgelauff/wiki-polis/issues/229) on 2026-12-10.

- **Two statements.** From the Report phase on, the full view can show, for two featured statements, which share of participants gave each combination of answers in the informed opinion round. It is offered only when at least 25 people took part in that round; in a smaller consultation the server does not read or send it. The public report and the site-admin preview do not have it.
- **Kept or changed.** The full report after close can show, for one featured statement at a time, the answer in Explore against the answer in the informed opinion round, counting only people who answered that statement in both rounds. It is offered only when at least 25 people responded in both rounds (the matched count of [#230](https://github.com/lgelauff/wiki-polis/issues/230)). It is never shown before close, in the public report or in the site-admin preview.
- **Counts.** Before close the table of two statements shows whole percentages and its base as a range of five. The full report after close adds exact counts, in both tables. The percentages before close are there to match the rest of the report before close, which shows no exact counts. They are not a privacy protection: with 50 people or fewer in a table, a whole percentage and a range of five give the exact count.
- **Floor.** A table with fewer than 10 people in it is withheld as a whole.
- **Small rows and columns.** A table is also withheld as a whole when one of its rows or columns holds at least one person but fewer than 5. The rows and columns are those of the form with agree, pass and disagree; for two statements, the form with agree and disagree only is withheld together with it. An empty row or column withholds nothing. The reason: a row with one person in it shows that person's answer to the other statement, and because every pair of statements has a table, it would show their answers to all statements, and in the kept-or-changed table their earlier answer as well. Taking that person out of the other tables would then expose the next one. This is a conservative default set during review on 2026-12-11; the owner may change the number or drop the rule (`MIN_ANSWER_TOTAL` in `services/answer_views.py`). In small consultations it withholds most tables, mostly because only a few people passed on a statement.
- **Cells.** No single cell is suppressed (owner, 2026-12-10): a table is shown whole or not at all, and a cell in a shown table can hold one person. The cell rule for subgroup tables above does not apply to these tables.
- **Opening pair.** The view of two statements opens on a pair whose table is shown.
- **Own cell.** A joined participant's own cell is marked on their own page, from their own answers. Each table itself is the same for every reader. The own Explore answer is read only where the kept-or-changed table is shown.

## What figures can be shown

- **Minimum base.** An opinion figure and anything derived from it are withheld if its own base is below 10. For a percentage of responses, the base is all responses. For an agreement share or label, use agree plus disagree. For a group, use its member count. For a shift, apply the floor to each round separately.
- **Rounding.** Percentages are whole numbers, rounded once from integer counts, with ties rounded away from zero. Calculate shifts from the exact shares and round the difference once, also with ties away from zero, so a shift of −12.5 points shows as −13 and +12.5 as +13. This replaces the “round half up” of the earlier decision (D1); for percentages, which are never negative, the two agree.
- **Subgroup tables.** When a table crosses opinions with subgroups, counts from 1 to 4 display as “<5”. Suppress other cells when the row or column totals would reveal a suppressed value. This applies when the app adds such a table.
- **Live participation.** Participant counts shown outside the admin views before close use ranges of five, such as “<5”, “5–9” and “10–14”. Admin views and post-close participant counts use exact numbers.
- **Phase 2 opinion groups.** Joined participants can see them in Intermediate results only when at least 25 people took part and every group has at least 10 members. If any group falls below 10, withhold the entire group section. Each reported position still needs a sufficient response base of its own.

The server's shared reporting rules apply the floors, rounding, ranges and audience restrictions before data reaches the client. A figure below the floor can carry a withholding notice. Rankings, labels and other derived figures must respect the same floor.

## Admin views

- Opinion results in admin views come from finished rounds only, including the Largest shift figure, which waits for informed voting to end. Featured selection withholds the agree/pass/disagree split as well as the agreement share when the applicable base is too small. The moderation Statements page retains exact tallies for its moderation work.
- The site-admin report preview shows the phases that have finished under the live moderation filter, including Phase 2 opinion groups. While the filter excludes any participant, the preview withholds the opinion groups for now (Q86: recompute pending). Each group with at least 10 members can show a rough size and its two or three most distinguishing statements, subject to the response floor. A smaller group appears only as “fewer than 10 people”. The preview has no full per-statement group table. It warns site admins to share groups only if the preview is intended as the final report.
- The preview is provisional. Opening it before publication is audited as `report.preview`. After publication, the link opens the published report.

The standalone `polis_report` tool has its own [methodology](tools/polis_report/METHODOLOGY.md).
