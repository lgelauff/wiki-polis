# Results access and reporting

These rules apply to the wiki-polis pages and APIs in every consultation access mode. They record the decisions in [#568](https://github.com/lgelauff/wiki-polis/issues/568) and [#233](https://github.com/lgelauff/wiki-polis/issues/233), including the updates of 2026-12-01, and the owner's decision of 2026-12-11 on percentage bands before the final report.

## Who can see results, and when

A joined participant has a participation record for the consultation. This applies to Wikimedia and single-consultation access-code accounts. Before close, the consultation's access checks still apply. Signed-out visitors and people who have signed in without joining get no results. Moderators, organizers and site admins have separate access in the admin views appropriate to their roles. Their roles alone grant no access to the participant results tabs before close.

Results visibility follows the consultation's `closed_at`, whether the viewer has joined, and whether the relevant round has ended. The server applies the same rules to pages, tab and output links, and API responses. The legacy Personal results and Full public results phase flags are workflow controls. Setting them in Advanced mode cannot release results early. Scheduled and manual phase changes follow the same rules.

| Surface | Before close | After close |
|---|---|---|
| Explore packs (`/explore/packs` API) | During Explore, participants can review only their own answers in each completed pack. The comparison with others opens only when Intermediate results are available. It uses the same reporting floor (at least 10 responses), percentage bands and voter ranges. It withholds aggregates for meta statements and omits hidden statements. In a consultation with the results of each pack switched on (beta, [#505](https://github.com/lgelauff/wiki-polis/issues/505)), the same comparison also opens during Explore, for the reader's own completed packs, and fixes their answers in that pack. | Unavailable. |
| Argument map | Joined participants see ranked argument text once the Arguments phase has ended. The voting deck keeps its per-participant order. Hidden arguments and statements hidden in either voting round are omitted. | The map links to the published report. The download uses only the argument text the reader can see there. |
| Intermediate results (`/intermediate-results` API) | Joined participants, once Explore voting (phase 2) has ended, starting in phase 3. Opinion groups follow the Phase 2 publication rule below. | The intermediate-results tab and API are unavailable. |
| Preliminary results (`/results` API) | Joined participants, from the Report phase when informed voting (phase 6) has ended. The preliminary view covers the informed round alone. | The final report replaces the preliminary view. |
| Final report (`/c/<slug>/report`, `/results` API) | Unpublished. | Everyone can read the public report. Joined participants, organizers and site admins can read the full report. |
| About figures | Joined participants. Participant counts appear in ranges before close. | Joined participants retain the full About figures. Other viewers get only the exact participant count per round. The public view withholds consultation text that requires access. |
| Moderation log | Joined participants, and the consultation's moderators and organizers without joining. The About link can include the event count. | The consultation's moderators and organizers keep the same full log as before close; only entries whose participant or moderator account was deleted or disconnected are redacted. No account-deletion or disconnect path exists yet; when one is added, it must null that entry's pseudonym, actor and time for staff too. Everyone else can read the public log. It keeps the moderator's Wikimedia username and the order of events, uses “a participant” in place of each affected participant's pseudonym and omits event times. About shows the event count only to joined participants and to the consultation's moderators and organizers. |

Routes that skip informed voting have no informed-round figures. Their final report uses the rounds that were held, and lists every approved Explore statement except the meta statements, not only the featured ones ([#760](https://github.com/lgelauff/wiki-polis/issues/760)). It shows no opinion groups. Pausing an open consultation does not publish its results. After a closed consultation is archived, it stays in the joined participant's list and the same audiences retain the same access to its results.

**The Arguments beta** ([#400](https://github.com/lgelauff/wiki-polis/issues/400)). While the step runs, participants get the order of the reasons and no tick counts. The argument map after the step follows the row above: ranked text, no numbers, and no mark on reasons the organizers added. Equally ticked reasons are listed newest first everywhere in the beta, and oldest first in the current version. The full final report adds how many people ticked each reason, and marks the organizers' reasons. The base is the number of people who ticked at least one visible reason on that statement. Below the floor of 10, the statement shows the order and no numbers. Above it, a reason ticked by fewer than 5 people reads “ticked by fewer than 5 people”, and the number itself is not sent. Every reader of the final report can see that the consultation used a trial version of the step. Nothing is tested for significance.

The public report includes eligible percentages, cross-round shifts and the kept-or-changed counts (see *Tables that cross two answers*). Other statement-level counts and opinion groups are reserved for the full report and remain subject to the reporting rules below. The exact count of people who took part in both rounds belongs only in the full report after close, when it can be computed by matching the Polis user IDs across the two rounds. See [#230](https://github.com/lgelauff/wiki-polis/issues/230).

Results are aggregate. They contain no voter pseudonyms, individual votes or membership lists. A personal results view belongs only to the participant it describes.

## The published report is a stored copy

Decided in [#759](https://github.com/lgelauff/wiki-polis/issues/759). Publishing builds the report once and stores two copies of it: one as an organizer reads it and one as the public reads it. The report page is served from the copy, so moderation after publication does not change it. Joined participants read the organizers' copy without the parts reserved for organizers; their own answers are added per request and never stored.

Only a site admin can regenerate the report from the current data. That adds a new version, which replaces the published one and gives its own date as the publication date. It is audited as `report.regenerate` and listed in the public moderation log. Earlier versions stay available with their dates ([#766](https://github.com/lgelauff/wiki-polis/issues/766)): organizers and site admins read the organizers' copy of an earlier version, and everyone else, joined participants included, reads its public copy. A site admin can withdraw an earlier version, but not the current one: its page and PDF then answer as an unknown version does and it leaves the list, for everyone except site admins. This can't be undone, and it is audited as `report.version.withdraw` and listed in the public moderation log.

A report published before copies were stored, or whose copy could not be made, is still computed live. The page says so to organizers and site admins.

## Participant removals (#660)

A ban prevents future participation. All existing responses still count in both rounds,
including participation totals, response tables, shifts, opinion groups and meta statements.
The final report shows the number of participants removed from the results to every reader,
including when it is zero. The system account used to seed statements is never a participant
and does not count as a removal. The minimum sizes for publishing figures still apply.

Proto currently removes no participants from results. Polis participant numbers belong
to a single round and the saved opinion groups cannot be recomputed for a different set
of voters. A nonempty participant exclusion in either round therefore stops a report
with HTTP 503 before figures can be combined. Stored versions are checked independently.
An older public copy gets its removal count only from the same version's full copy.
A missing or unsupported full count prevents serving that version.

## Hidden featured statements

A rejection in Explore also excludes the corresponding informed-vote statement.
Proto matches the two by the stored featured selection, since each Polis conversation
assigns its own statement numbers. A statement hidden in either round stays out of
the informed tallies, answer tables, arguments and opinion group descriptions. That
also holds when it is removed from Featured, before or after it is hidden in Explore:
the removal's audit entry keeps both statement numbers.
Preliminary results and both previews use current decisions. Approving a statement
again restores its existing responses and arguments.

Publication and regeneration require a successful moderation read for each reported
round. An unavailable read stops the operation with a retryable error. The report
stores the Explore exclusions separately from the informed exclusions. Subsequent
moderation leaves the published copy unchanged until a site admin regenerates it.
If every featured selection is hidden in Explore, the report uses the approved
non-meta Explore statements alone and omits Arguments and informed voting. The
consultation retains its phase history.

## A participant's own answers

Decided in [#229](https://github.com/lgelauff/wiki-polis/issues/229) on 2026-12-10. From the Report phase on, the results mark a joined participant's own answers on the figures that participant may already see. The answers are read from the Polis database for that one request, by the participant's own subject for the consultation, and go into that response only: not into a cache shared between readers, the server-side session, a log, an audit entry or a stored report. A role alone gives no marks: an organizer or moderator who did not join, the report preview and signed-out readers see the same figures without them. When the answers cannot be read, the results show without marks. While the report leaves any participant out of its figures (moderation), nobody gets marks: the app cannot tell from the excluded Polis participant numbers whether the reader is one of them, and a mark would sit on figures that do not count them. Opinion groups are not part of this view.

A final report without an informed opinion round shows the Explore round's figures, so it marks the reader's own Explore answers, under the same rules.

## Private marks on the published report (#730)

The current report marks a joined reader’s own submissions by their Explore statement numbers, including completed rewordings. An argument gets a mark at its rank only when the author, consultation, statement, side and text match a single published entry. Duplicate text, hidden arguments and arguments added since the stored version get no mark. The marks are added to the reader’s own copy after the server selects the report. The saved personal HTML contains those marks. Anonymous reports, earlier versions, the published copies, the argument download and previews have none.

The share matching the reader’s response is highlighted only on a card that shows that share. The Explore response comes from the existing personal comparison when both answers are available. An outlined band identifies the reader’s move only on a visible flow. Group labels describe aggregate response patterns. They never assign the reader to a group.

## Tables that cross two answers

Decided in [#229](https://github.com/lgelauff/wiki-polis/issues/229) on 2026-12-10.

- **Two statements.** From the Report phase on, the full view can show, for two featured statements, which share of participants gave each combination of answers in the informed opinion round. It is offered only when at least 25 people took part in that round; in a smaller consultation the server does not read or send it. The public report and the preliminary report preview do not have it.
- **Kept or changed.** The final report shows every reader, signed in or not, per featured statement, the answer in Explore against the answer in the informed opinion round, counting only people who answered that statement in both rounds ([#728](https://github.com/lgelauff/wiki-polis/issues/728)). A statement with fewer than 10 such people shows no numbers. The counts sent are exact; the page shows a move of 1 to 4 people as “fewer than 5”, which is a display choice, not a privacy guarantee. It is not in the preliminary results or the preliminary report preview.
- **A participant's own minimum.** A participant sees the table of two statements only if they themself gave at least 10 responses in the consultation (`MIN_OWN_RESPONSES` in `services/reporting_rules.py`, equal to the base minimum; owner decision B3-P30). Every response counts, passes included, over all rounds of the consultation. Below it, or when the number cannot be read, the server leaves that table out of that participant's response; the rest of the page is unchanged. The number is read for that request only, by the participant's own subject, and goes into no session, cache, log or audit entry. Organizers and site admins who did not join are not held to it: they see the table after close, without own marks. An organizer who joined is a participant here and is held to it.
- **Counts.** Before close the table of two statements shows each cell as a band of ten points and its base as a range of five, like every percentage before the final report (see Percentage bands). The full report after close shows whole percentages and adds exact counts, in both tables. The bands are a coarser figure, not a guarantee: the cells of a table add up to its base, so bands and a range can still narrow a cell down.
- **Support line.** The line that places each featured statement by its agree share in the informed opinion round uses the same figures as the rest of the page: before close the share is a band and the statement is placed at the band's middle, as a vote bar draws it, with the lowest band (under 10%) at 0; after close it is the whole percent.
- **Floor.** A table with fewer than 10 people in it is withheld as a whole.
- **System account.** Both tables leave out the Polis system account of each round (the participant whose Polis uid is the conversation's owner): seeding gives it a pass on every statement, which is not an answer. It is left out in the query itself, not through the moderation filter, so it never counts as an excluded participant.
- **Small rows and columns.** There is no rule for them (owner's decision of 2026-12-11): a table at or above the floor is shown whatever its rows and columns hold. A row or column can hold one person. A reader who knows one answer of that person can then read the person's other answers from the tables of two statements.
- **Cells.** No single cell is suppressed (owner, 2026-12-10): a table is shown whole or not at all, and a cell in a shown table can hold one person. The cell rule for subgroup tables above does not apply to these tables.
- **Opening pair.** The view of two statements opens on a pair whose table is shown.
- **Own cell.** A joined participant's own cell is marked on their own page, from their own answers. Each table itself is the same for every reader. The own Explore answer is read only where the kept-or-changed table is shown.

## What figures can be shown

The rules below about excluded participants describe what happens when the moderation filter leaves a participant out. Today nothing does: blocking someone does not remove the votes they already cast, and that is intended (owner decision 2026-12-21). Statements hidden in either round are left out (see *Hidden featured statements*). Hiding on the Statements page takes a featured statement out of the report, also after an informed vote. Removing it from Featured takes it out of the report's list of statements. While informed voting is open, that removal also hides it in the informed round. After that it does not, so the text of a statement that is not hidden can still appear as a position of an opinion group.

- **Minimum base.** An opinion figure and anything derived from it are withheld if its own base is below 10. For a percentage of responses, the base is all responses. For an agreement share or label, use agree plus disagree. For a group, use its member count. For a shift, apply the floor to the people who responded in both rounds. A statement card shows the measured shift from 10 points up or down, and below that only “shift <10”, without a significance test (owner decision 2026-12-30).
- **Rounding (final report).** After close, percentages are whole numbers, rounded once from integer counts, with ties rounded away from zero. Calculate shifts from the exact shares and round the difference once, also with ties away from zero, so a shift of −12.5 points shows as −13 and +12.5 as +13. This replaces the “round half up” of the earlier decision (D1); for percentages, which are never negative, the two agree.
- **Percentage bands (before the final report).** Provisional; owner decision 2026-12-11. Every percentage of responses shown before close is a band of ten points, not a whole percent: an exact figure such as 53% says more than a small group supports. This covers Intermediate results, Preliminary results and the preliminary report preview. The final report preview is the exception (see *Admin views*). The bands are 0–10, 10–20, …, 90–100. A share exactly on an edge belongs to the upper band (10% is in 10–20), and 100% is in 90–100. The server computes the band from the integer counts and sends only the band. A band is a coarser figure, not a guarantee: agree, pass and disagree add up to 100%, so when all three shares are multiples of ten, the exact shares can be inferred from the three bands (accepted, owner decision 2026-12-12). Anything drawn from a percentage, such as a bar's width, uses the middle of its band. The floors above come first: a withheld figure stays withheld. The shift between rounds is withheld before close, because an exact shift would narrow the two bands it sits between; rows can still be ordered by it. Where the page ranks statements itself (highest agreement, most divisive), it ranks by band, and statements in the same band keep the server's order. The band width is one constant (`PERCENT_BAND_WIDTH` in `services/reporting_rules.py`); the exact edges will be fine-tuned later. The final report is unchanged. Two organizer work tools are not results views and are not banded (owner decision 2026-12-12 for the Featured selection page): the moderation Statements page keeps its exact tallies, and the admin Featured selection page shows moderators each candidate's whole agreement percent with its agree, disagree and pass counts before close.
- **Subgroup tables.** When a table crosses opinions with subgroups, counts from 1 to 4 display as “<5”. Suppress other cells when the row or column totals would reveal a suppressed value. The server does this in one place (`reporting_rules.suppress_cells`). Percentages appear only for shown counts, at a base of at least 10.
  - *What it protects against.* A reader who knows every shown count, every row and column total, what each mark means (“<5” is 1 to 4; any other withheld count is 0 or at least 5), and the rule itself, including how it picks the cells to withhold. For this reader every hidden cell, small or withheld, keeps at least two possible values. The server checks this by listing the tables that fit what is shown and for which the rule would hide the same cells. If the check fails, or would take too long, no cell of that table is shown.
  - *What it does not protect against.* Two possible values can be close together, such as 1 or 2: the count is not exact, but the range can be narrow. A group in which every response is the same answer is shown in full, because it has no count from 1 to 4. A reader with knowledge from outside the report (who is in a group, how someone answered) can narrow a hidden count further. The check covers one table at a time: it does not combine several statements, or two views of a report between which the groups were computed again. That a statement's table is withheld is itself visible.
- **Meta statements.** A meta statement asks about the participant, not the topic, and is asked in the Explore round only ([#322](https://github.com/lgelauff/wiki-polis/issues/322)). The full report, and the report preview once Explore has ended, list the overall answers to each, under the minimum base. The answers per Explore opinion group are a subgroup table for organizers and site admins only: in the final report after close and in the report preview before close. The server leaves that table out of every other response. The whole table is withheld, with one line and no numbers, if any Explore group has fewer than 10 members or if moderation excluded a participant. One statement's table is withheld if a group gave fewer than 10 responses to it. Voters in no opinion group count as one more row when the small-count rule is applied, so subtracting the groups from the overall answers gives no count from 1 to 4 away; that row is never shown, and the statement is withheld if the groups hold more answers than the overall count. Before the final report (the preliminary report preview) the overall answers are bands like every other tally, and a shown cell of the per-group table is a band without its count; which cells are hidden is decided on the exact counts (owner decision 2026-12-15). A ban does not count as moderation excluding a participant for this rule (owner decision 2026-12-15). At publication the report saves the meta statements, their overall counts and each Explore group's answers to them with its other frozen data; the published report is built from that copy, so moderating a meta statement or Polis regrouping the Explore round afterwards leaves it as published. Where that copy is missing (reports published before this, or whose read failed at publication, the opinion groups' included), the meta statements are read from Polis when the report is built: at publication or regeneration for a stored report, on every view for a report computed live.
- **The system account.** Proto creates and seeds each Polis round with one system account, the owner of the Polis conversation. Seeding a statement casts an automatic pass from it ([ref_polis-data-model.md](ref_polis-data-model.md), “Submitting a statement casts a vote”); those passes are not responses. The system account is left out of every figure in the report, the preliminary and intermediate results and the About figures: participant counts, opinion-group sizes, per-statement tallies in both rounds, the meta-statement answers overall and per group, and the consensus counts (owner decision 2026-12-12, Q173). It is identified only as the round's owner, never by a fixed participant number. Polis still places it in an opinion group when it clusters. Proto removes it from that group's size and tallies, using its votes as of the saved math (a vote it casts after the last math run is not taken out of numbers that never held it), but cannot recompute the grouping or the distinguishing statements, which stay as Polis computed them with it. Likewise, which statements count as consensus stays as Polis computed it; only the counts shown for them are adjusted. If its group falls below 10 members once it is removed, the usual group rules apply.
- **Live participation.** Participant counts shown outside the admin views before close use ranges of five, such as “<5”, “5–9” and “10–14”. Admin views and post-close participant counts use exact numbers.
- **Phase 2 opinion groups.** Joined participants can see them in Intermediate results only when at least 25 people took part and every group has at least 10 members. If any group falls below 10, withhold the entire group section. Each reported position still needs a sufficient response base of its own. The Initial clustering output uses the same results as the tab. It highlights a difference only when Polis names agreement in one group and disagreement in another as representative responses to the same approved topic statement and both positions can be shown. These are examples of distinguishing responses, without a claim about majorities. Group descriptions use the visible positions in Polis order. They do not identify members or include answers to meta statements.

The server's shared reporting rules apply the floors, rounding, bands, ranges and audience restrictions before data reaches the client. A figure below the floor can carry a withholding notice. Rankings, labels and other derived figures must respect the same floor.

## Admin views

- Opinion results in admin views come from finished rounds only, including the Largest shift figure, which waits for informed voting to end. Before close it names the statement without the size of its shift. Featured selection withholds the agree/pass/disagree split as well as the agreement share when the applicable base is too small. The moderation Statements page retains exact tallies for its moderation work.
- The preliminary report preview shows the phases that have finished under the live moderation filter, including Phase 2 opinion groups. The same participant policy applies to the preview and the final report. Each group with at least 10 members can show a rough size and its two or three most distinguishing statements, subject to the response floor. A smaller group appears only as “fewer than 10 people”. The preview has no full per-statement group table. It warns its readers to share groups only if the preview is intended as the final report. Its percentages are bands and it shows no shift, as above. Before close the preview sends no agree, pass or disagree counts, and the number of responses per statement as a range of five such as “20–24” (owner decisions 2026-12-11 and 2026-12-12): bands beside an exact number of responses would give the exact counts back. After close the number is exact.
- The final report preview (`?mode=final`) shows the report as Publish would publish it now: whole percentages, exact counts, shifts and the tables that cross two answers. It is offered in the Report phase, once no participation phase is open.
- Both previews are open to the consultation's organizers and to site admins, with the same content; moderators can't open them. They are provisional. Opening one before publication is audited as `report.preview`. After publication, the link opens the published report.
- Site admins can also preview the report as participants would see it (`?view=participant`), in any phase and without anyone's own answers. They can switch between the preliminary results and the report at publication.

The standalone `polis_report` tool has its own [methodology](tools/polis_report/METHODOLOGY.md).

## Published statement data (#322)

A final report with results offers a CSV of its published statements. The
`number` column is the statement's number in the report, counted from 1 (its
Polis id plus one); it is blank for meta statements. The
`meta` column is `true` for questions about the participant and `false` for
topic statements. For each round the file gives the published percentages and
a status. Suppressed cells are blank with status `withheld`. Missing tallies
are `unavailable`. Meta statements are only asked in Explore, so their informed
columns are blank with status `not_asked`.

The export uses the selected version, including any wording corrections in
that version. It omits original wording, author and viewer fields, group rows,
raw responses and individual votes. Preview and preliminary results have no
such download. The separate decision on releasing individual data is #231.

## Earlier contributions after access loss (#407)

An expired invitation, failed eligibility recheck or withdrawn code prevents
further action. It does not withdraw earlier answers or preferences. The same
holds for moderation bans. Submitted text and subsequent votes on it survive.
There is no organizer control to change historical results.

[The two-round rehearsal](tests/test_contribution_invalidation.py) runs the
actual tally and matched-person queries on two invented voters. The example
uses different local numbers for the same person in each round.

| Explore IDs omitted | Informed IDs omitted | People still matched |
| --- | --- | ---: |
| None | None | 2 |
| 7 | 7 | 0 |
| 7 | 9 | 1 |

A future implementation needs a reversible, audited decision per membership,
two separately resolved sets of round IDs and a matching set of local argument
voters. The decision must lock at close and survive later identity unlinking.
Exclude only the selected votes and preferences. Keep submitted statements,
rewordings and arguments. Removing the last response yields no publishable
percentage, never a zero percent share.

The earlier idea of retaining the old clusters conflicts with #660.
Even the third row above cannot be published using the original clusters.
Before enabling removal, a replacement calculation must use the same selected
population for opinion groups, comparisons, family totals and all other
summaries. A request to recompute the full population cannot establish this.
The publication decision also needs to cover earlier copies and whether a
statement with no remaining responses is listed. No previously published
version is rewritten by changing access.
