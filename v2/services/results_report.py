"""Privacy-safe participant results/report projection."""

from datetime import timezone

from services import reporting_rules
from services.arguments_version import BETA
from services.vote_choices import POLIS_CHOICES


def utc_iso(value) -> str | None:
    """A stored date as the API's UTC timestamp; a naive date is taken as UTC."""
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _tally(value: dict | None, *, exact_counts: bool, banded: bool) -> dict | None:
    """Floor, round or band, and (for the public) drop the counts; see
    services.reporting_rules."""
    return reporting_rules.tally(value, exact_counts=exact_counts, banded=banded)


# Which row of the results holds each round's counts.
ROUND_ROW = {'initial': 'p2', 'informed': 'p6'}


def _choice(vote: int | None) -> str | None:
    """The viewer's own vote as a stable identifier, from the raw Polis value.

    Polis encodes -1 = Agree, 1 = Disagree, 0 = Pass in the vote table and API (the data
    export inverts the sign -- see ref_polis-data-model.md). This previously parsed the
    English label instead, which silently returned None for every vote once the labels
    read "Agreed"/"Disagreed"/"Passed": none of those match the identifiers below. The
    SPA translates the identifier, so no display text crosses the API for it.
    """
    return POLIS_CHOICES.get(vote) if vote is not None else None


def _personal_delta(row: dict) -> dict | None:
    initial = _choice(row.get('my_p2_vote'))
    informed = _choice(row.get('my_p6_vote'))
    if initial is None or informed is None:
        return None
    return {
        'initial': initial,
        'informed': informed,
        'changed': initial != informed,
    }


class ReportPublished(RuntimeError):
    """A preview was asked for after publication; the published report replaces it."""

    def __init__(self, report_link: str):
        super().__init__('The report is already published.')
        self.report_link = report_link

def build_results_report(
    *, conversation, phase6_results: dict | None, output_context: dict,
    participation, reveal_state: str | None,
    self_link: str, conversation_link: str, about_link: str,
    identity_reveal_link: str | None,
    full_view: bool,
    phases: list[dict],
    opinion_groups: list[dict] | None = None,
    matched_rounds: int | None = None,
    initial_opinion_groups: list[dict] | None = None,
    preview: bool = False,
    informed_in_route: bool = True,
    answer_pairs: dict | None = None,
    answer_changes: list | None = None,
    paired_shifts: dict | None = None,
    contributions: dict | None = None,
    meta_statements: list[dict] | None = None,
    meta_statements_by_group: dict | None = None,
    statement_families: dict | None = None,
    arguments_beta: bool = False,
) -> dict:
    """Build the results report. ``preview`` marks a report preview, never published.

    ``phase6_results`` may hold the Explore round's results (``'informed_round': False``,
    #598) in a preview before the informed opinion round has results, or in a published
    report for a route that skips informed voting; ``dataAvailability.informedRound`` then
    says so. Previews also identify the rounds used (``context.sources``) and carry each
    statement's arguments. ``informed_in_route`` says whether the route includes informed
    voting.

    ``full_view`` is for participants of the process, its organizers and site admins: exact
    counts and opinion groups. Everyone else gets the public view (decision 4, D8):
    percentages only, no groups. Neither view carries numbers below the floor.

    Before the final report (preliminary results and a preview) every percentage is a band
    and the shift between rounds is withheld; see services.reporting_rules.
    ``phases`` is the route's timeline from services.phase_timeline: keys and dates only.
    ``answer_pairs`` is the built cross table of two statements (services.answer_views),
    or None where it is not offered; it goes to the full view only, never to a preview.
    ``answer_changes`` is the built flow of Explore against informed answers per
    statement (answer_views.build_answer_changes), or None; it goes to every reader of the
    final report, and to no preliminary results or preview. A reader's own two answers
    (``personalDelta``) go with it only in that reader's own view.
    ``paired_shifts`` maps a featured statement id to its shift among the people who
    responded in both rounds (reporting_rules.measured_shifts); the final
    report shows it to every viewer, as a single number. ``contributions`` holds the
    timeline's counts (statements, arguments, responses), final report only.

    ``meta_statements`` holds the overall answers to the Explore round's meta statements
    (services.meta_report) for the full view of the report. ``meta_statements_by_group`` is
    the per-group table: the caller passes it for organizers and site admins only, and
    leaves it None for everyone else. Both keys are left out of every other payload.
    ``statement_families`` (services.statement_families) goes to the full view of the
    final report only (#729). ``arguments_beta``: the consultation used the trial version of
    Arguments (#400), which the final report says to every reader if that phase ran.
    """
    results = phase6_results or {}
    detailed = bool(results.get('pg_available'))
    informed_held = phase6_results is not None and results.get('informed_round', True)
    # 'pending' while the informed opinion round can still come; 'skipped' when it will not.
    informed_round = (
        'included' if informed_held
        else 'pending' if informed_in_route and not conversation.closed_at
        else 'skipped'
    )
    # The published report's full shape (cross-round comparison, opinion groups). A site
    # admin's preview shows that shape too, so it looks as the report would if published now.
    report_shape = bool(conversation.closed_at) or preview
    final = bool(conversation.closed_at) and not preview
    # The viewer's own answers (#229, scope of 2026-12-10): only for someone who joined,
    # and only when this request read them. Never in a preview, which has no viewer.
    personal_lens = bool(
        not preview and participation and results.get('personal_lens_available')
    )
    # The flows (#728) go to every reader of the final report, signed in or not; never to
    # the preliminary results or a preview.
    changes_shown = bool(answer_changes is not None and final)
    statements = []
    for row in results.get('statements', []):
        viewer_choice = _choice(row.get('my_p6_vote')) if personal_lens else None
        statements.append({
            # The row's identity (#760): its Explore statement id. The featured statement
            # id only where the row is a featured statement; on a route without an
            # informed vote most rows are not.
            'statementId': row['statement_id'],
            'featuredStatementId': row.get('fs_id'),
            'statement': row['text'],
            # A corrected statement's text before the correction (#600): shown in the report
            # only, as a change in the statement line (owner B10-6, Q155).
            'originalStatement': row.get('original_text') if report_shape else None,
            # Cross-round aggregate comparison belongs to the published Report only.
            'initial': (
                _tally(row.get('p2'), exact_counts=full_view, banded=not final)
                if detailed and report_shape else None
            ),
            'informed': (
                _tally(row.get('p6'), exact_counts=full_view and report_shape, banded=not final)
                if detailed else None
            ),
            # The statement number organizers see (the Explore round's), when it has one.
            'number': row.get('number'),
            # Paired and tested (#728). Before the final report it is withheld: an exact
            # shift would narrow the two bands it sits between.
            'agreementShift': (paired_shifts or {}).get(row['fs_id']) if detailed and final else None,
            # Filled in below, once every statement's counts are known (#699).
            'clearMajority': None,
            # The viewer's own informed-round answer, for the support line.
            'viewerChoice': viewer_choice,
            # Opinion groups are not part of the personal view (#229): always None,
            # whatever a row holds. The fields stay in the schema for now.
            'viewerGroupChoice': None,
            'viewerMatchesGroup': None,
            # The viewer's own Explore and informed answers, for their own cell in the
            # change table: only where that table is shown.
            'personalDelta': _personal_delta(row) if personal_lens and changes_shown else None,
        })
        if preview or (final and full_view and row.get('arguments') is not None):
            # The preview (#598) and the full final report (#729): the public report has
            # no audience gate for participant text (#568).
            statements[-1]['arguments'] = {
                'for': list((row.get('arguments') or {}).get('pro', [])),
                'against': list((row.get('arguments') or {}).get('con', [])),
            }
            # The beta (#400), final report only: what belongs to each argument above, in
            # the same order.
            if final and row.get('argument_details') is not None:
                statements[-1]['argumentDetails'] = row['argument_details']
    # The clear-majority list (#699): set by the last round whose tally is shown, the
    # informed opinion round when it was held, else Explore (owner, 2026-12-18). At 70%
    # everywhere (owner, 2026-12-24): a band edge, so in the banded preliminary view the
    # list reveals nothing the bands do not.
    if detailed and informed_held:
        majority_round = 'informed'
    elif detailed and report_shape:
        majority_round = 'initial'
    else:
        majority_round = None
    if majority_round is not None:
        row_key = ROUND_ROW[majority_round]
        sides = reporting_rules.clear_majority({
            index: (int((row.get(row_key) or {}).get('n_agree') or 0),
                    int((row.get(row_key) or {}).get('n_disagree') or 0),
                    int((row.get(row_key) or {}).get('n_voters') or 0))
            for index, row in enumerate(results.get('statements', []))
        })
        for index, side in sides.items():
            statements[index]['clearMajority'] = {'round': majority_round, 'side': side}
    # The rounds the preview's numbers and texts come from, as phase identifiers.
    sources = []
    if preview and phase6_results is not None:
        if results.get('initial_round', True):
            sources.append('submission')
        if any(item['arguments']['for'] or item['arguments']['against'] for item in statements):
            sources.append('argument_mapping')
        if informed_held:
            sources.append('informed_voting')
    groups = (opinion_groups or []) if report_shape and full_view else []
    result_filter = results.get('filter')
    removed = len(result_filter.excluded_pids) if result_filter else 0
    links = {
        'self': self_link,
        'conversation': conversation_link,
        'about': about_link,
    }
    if identity_reveal_link:
        links['identityReveal'] = identity_reveal_link
    payload = {
        'slug': conversation.slug,
        'title': conversation.title,
        'publication': (
            'preview' if preview
            else 'final' if report_shape else 'preliminary'
        ),
        'resultsAvailable': phase6_results is not None,
        'openedAt': utc_iso(conversation.created_at),
        'closedAt': utc_iso(conversation.closed_at),
        'phases': phases,
        'context': {
            'phase': output_context['phase'],
            # A preview uses the report's output definition but is not final.
            'status': 'provisional' if preview else output_context['status'],
            'method': output_context['method'],
        },
        'participation': {
            # Preliminary results are a single-round surface, not a partial Report.
            'initialRound': reporting_rules.participant_count(
                results.get('p2_participants') if report_shape else None, exact=report_shape,
            ),
            'informedRound': reporting_rules.participant_count(
                results.get('p6_participants'), exact=report_shape,
            ),
        },
        'dataAvailability': {
            'detailedCounts': detailed,
            'opinionGroups': bool(groups or (preview and initial_opinion_groups)),
            'personalLens': personal_lens,
            'responseFloor': reporting_rules.min_total(),
        },
        'moderation': {
            'excludedStatements': (len(result_filter.excluded_tids) if result_filter else 0) if full_view else None,
            # The removal count is public after publication, even without ranked results.
            'excludedParticipants': removed if final or full_view else None,
        },
        'statements': statements,
        'opinionGroups': groups,
        'viewer': {
            'participating': participation is not None,
            'pseudonym': participation.pseudonym if participation else None,
            'revealState': reveal_state,
        },
        'links': links,
    }
    # The matched count belongs to the full report after close only; every other view
    # leaves the key out rather than sending it as null (pr-check Batch 2 must-fix 8).
    if conversation.closed_at and full_view and not preview:
        payload['participation']['matchedRounds'] = matched_rounds
    # Absent, not null, wherever the view is not offered (#229).
    if answer_pairs is not None and full_view and not preview:
        payload['answerPairs'] = answer_pairs
    if changes_shown:
        payload['answerChanges'] = answer_changes
    if final and contributions is not None:
        payload['contributions'] = contributions
    if report_shape and full_view and meta_statements is not None:
        payload['metaStatements'] = meta_statements
        if meta_statements and meta_statements_by_group is not None:
            payload['metaStatementsByGroup'] = meta_statements_by_group
    if final and full_view and statement_families is not None:
        payload['statementFamilies'] = statement_families
    if final and arguments_beta and any(
            phase['key'] == 'argument_mapping' and phase['state'] != 'not_started'
            for phase in phases):
        payload['argumentsVersion'] = BETA
    if preview:
        payload['initialOpinionGroups'] = initial_opinion_groups or []
        if initial_opinion_groups and 'submission' not in sources:
            sources.insert(0, 'submission')
        payload['context']['sources'] = sources
    if preview or (conversation.closed_at and not informed_in_route):
        payload['dataAvailability']['informedRound'] = informed_round
    # Staging only (#741): built with lowered minimums, so the page says it is a test. Kept
    # in the stored copy, whose figures were built with them.
    lowered = reporting_rules.lowered_minimums()
    if lowered:
        payload['dataAvailability']['lowerMinimums'] = lowered
    return payload


def stored_report_takes_own_answers(payload: dict) -> bool:
    """Whether a stored final report (#759) can carry a reader's own answers.

    The same rule ``_build_results_report_payload`` applies to a live report, read from the
    stored payload: detailed counts from the informed opinion round, and no participant
    left out by moderation (a mark would sit on figures that do not count that reader).
    """
    data = payload.get('dataAvailability') or {}
    return bool(
        payload.get('resultsAvailable')
        and data.get('detailedCounts')
        and data.get('informedRound', 'included') == 'included'
        and not ((payload.get('moderation') or {}).get('excludedParticipants') or 0)
    )


def report_takes_own_explore_answers(payload: dict) -> bool:
    """Whether a final report without an informed opinion round can mark a reader's answers.

    The figures are then the Explore round's, so the marks are the reader's Explore answers.
    As with the informed round, nobody gets marks while moderation leaves a participant out.
    """
    data = payload.get('dataAvailability') or {}
    return bool(
        payload.get('resultsAvailable')
        and data.get('detailedCounts')
        and data.get('informedRound') == 'skipped'
        and not ((payload.get('moderation') or {}).get('excludedParticipants') or 0)
    )


def mark_own_explore_answers(payload: dict, own: dict) -> None:
    """Mark a reader's own Explore answers, in place. ``own``: Explore statement id to vote."""
    for statement in payload.get('statements', []):
        statement['viewerChoice'] = _choice(own.get(statement['statementId']))
    payload['dataAvailability']['personalLens'] = True


def mark_own_answers(payload: dict, own: dict) -> None:
    """Mark a reader's own answers on a copy of a stored final report (#759), in place.

    ``own`` maps a featured statement id to the raw Polis votes read for this request
    (``my_p6_vote``, and ``my_p2_vote`` where the flows are shown), as
    ``_with_own_answers`` reads them for a live report. The fields are set as
    ``build_results_report`` sets them for a reader whose answers could be read.
    """
    changes_shown = 'answerChanges' in payload
    for statement in payload.get('statements', []):
        row = own.get(statement['featuredStatementId']) or {}
        statement['viewerChoice'] = _choice(row.get('my_p6_vote'))
        statement['personalDelta'] = _personal_delta(row) if changes_shown else None
    payload['dataAvailability']['personalLens'] = True
