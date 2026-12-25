"""A featured statement hidden on the Statements page stays out of the report (#783).

Hiding acts on the Explore round; the report of a consultation with an informed vote is
built from the informed round, which numbers its statements differently. The ids below are
chosen so that using one round's id in the other drops the wrong statement.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

import app as app_module
from db import (
    Argument, FeaturedStatement, Participation, PublishedReport, StatementRevision, db,
)
from services.polis_math import OpinionGroup, OpinionPosition, RoundOpinionMath

EXPLORE, INFORMED = 'abc1234567', 'p6conv1234'
TIDS = {1: 2, 2: 3, 3: 1}                       # Explore id -> informed id
HIDDEN = 2                                      # the Explore id hidden in these tests
RESULTS = '/api/v1/conversations/test-conv/results'
CONFIRMED = {'confirmedPreconditionIds': [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]}
TALLY = {'n_agree': 20, 'n_disagree': 6, 'n_pass': 4, 'n_voters': 30}
FLOW = {(-1, -1): 20, (1, 1): 6, (0, 0): 4}


class Polis:
    """The voting service: ``hidden`` and ``pending`` are Explore ids; ``unreadable`` holds
    the rounds whose statements cannot be read."""

    def __init__(self):
        self.hidden, self.pending = set(), set()
        self.informed_hidden, self.unreadable = set(), set()
        self.client = MagicMock()
        self.client.get_statements.side_effect = self.statements
        self.client.get_phase6_vote_counts.side_effect = (
            lambda _zinvite, tids, _pids: {tid: dict(TALLY) for tid in tids})
        self.client.get_phase6_participant_count.return_value = 30
        self.client.get_matched_round_participant_count.return_value = 30
        self.client.get_polis_stats.return_value = None
        self.client.get_valid_vote_count.return_value = 90
        self.client.get_round_opinion_math.side_effect = self.math
        self.client.get_answer_change_counts.side_effect = (
            lambda _p2, _p6, pairs, **_kw: {informed: dict(FLOW) for _explore, informed in pairs})
        self.client.get_answer_pair_counts.return_value = {}

    def statements(self, zinvite):
        if zinvite in self.unreadable:
            return None
        explore = zinvite == EXPLORE
        hidden = self.hidden if explore else self.informed_hidden
        pending = self.pending if explore else set()
        rows = [{'tid': tid if explore else TIDS[tid], 'txt': f'Text {tid}'} for tid in TIDS]
        return ([row for row in rows if row['tid'] in pending],
                [row for row in rows if row['tid'] not in hidden | pending],
                [row for row in rows if row['tid'] in hidden])

    @staticmethod
    def math(zinvite):
        tids = list(TIDS) if zinvite == EXPLORE else list(TIDS.values())
        group = OpinionGroup(15, {tid: dict(TALLY) for tid in tids},
                             tuple(OpinionPosition(tid, 'agree') for tid in tids))
        return RoundOpinionMath(30, (group, group), ())


@pytest.fixture
def polis():
    fake = Polis()
    with patch('app._polis_server_client', return_value=fake.client), \
            patch('app.PolisParticipantClient') as participant_client:
        participant_client.return_value.get_results.return_value = None
        yield fake


@pytest.fixture
def review(conversation):
    """A consultation after its informed vote, in Report, unpublished. The statement the
    tests hide is a corrected one (#600, "2a"); each statement has one argument."""
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = INFORMED
    for explore_tid, informed_tid in TIDS.items():
        db.session.add(FeaturedStatement(
            conversation_id=conversation.id, polis_statement_id=explore_tid,
            phase6_polis_statement_id=informed_tid, statement_text=f'Text {explore_tid}',
            confirmed_by_admin=True,
            arguments=[Argument(side='pro', body=f'Argument {explore_tid}')],
        ))
    db.session.add(StatementRevision(
        conversation_id=conversation.id, polis_statement_id=HIDDEN,
        old_text=f'Text {HIDDEN}', new_text=f'Text {HIDDEN} corrected',
    ))
    db.session.commit()
    return conversation


def _get(client, url):
    app_module._invalidate_phase6_results_cache()
    response = client.get(url)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def _preview_url(conversation, mode=''):
    return f'/api/v1/admin/conversations/{conversation.id}/report-preview{mode}'


def _publish(client, conversation):
    return client.post(
        f'/api/v1/admin/conversations/{conversation.id}/publication', json=CONFIRMED)


def _listed(report):
    return sorted(row['statementId'] for row in report['statements'])


def _assert_left_out(report):
    assert _listed(report) == [1, 3]
    text = json.dumps(report)
    assert f'Text {HIDDEN}' not in text and f'Argument {HIDDEN}' not in text


def _group_statements(report):
    return [[row['statement'] for row in group['positions']] for group in report['opinionGroups']]


def test_a_hidden_featured_statement_is_left_out_of_the_whole_report(
    admin_client, review, polis,
):
    polis.hidden = {HIDDEN}
    assert _publish(admin_client, review).status_code == 201
    stored = PublishedReport.query.filter_by(conversation_id=review.id).one()
    featured = FeaturedStatement.query.filter_by(polis_statement_id=HIDDEN).one()

    for report in (stored.full_payload, stored.public_payload):
        _assert_left_out(report)
        changes = [row['featuredStatementId'] for row in report['answerChanges']]
        assert len(changes) == 2 and featured.id not in changes
        assert report['contributions']['arguments'] == 2
    assert _group_statements(stored.full_payload) == [['Text 1', 'Text 3']] * 2
    assert stored.full_payload['moderation']['excludedStatements'] == 1
    # The snapshot keeps its format, in the informed round's numbering.
    assert review.report_filter_snapshot['excluded_tids'] == [TIDS[HIDDEN]]


@pytest.mark.parametrize('mode', ['', '?mode=final'])
def test_both_previews_leave_it_out(admin_client, review, polis, mode):
    polis.hidden = {HIDDEN}
    report = _get(admin_client, _preview_url(review, mode))
    _assert_left_out(report)
    assert _group_statements(report) == [['Text 1', 'Text 3']] * 2


def test_the_preliminary_results_leave_it_out(auth_client, participant, review, polis):
    db.session.add(Participation(conversation_id=review.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    db.session.commit()
    polis.hidden = {HIDDEN}
    report = _get(auth_client, RESULTS)
    assert report['publication'] == 'preliminary'
    _assert_left_out(report)


def test_approving_again_before_publishing_brings_it_back(admin_client, review, polis):
    polis.hidden = {HIDDEN}
    _assert_left_out(_get(admin_client, _preview_url(review, '?mode=final')))
    polis.hidden = set()
    assert _publish(admin_client, review).status_code == 201
    report = _get(admin_client, RESULTS)
    assert _listed(report) == [1, 2, 3]
    row = next(row for row in report['statements'] if row['statementId'] == HIDDEN)
    assert row['arguments']['for'] == [f'Argument {HIDDEN}']
    assert row['informed']['counts']['voters'] == 30
    assert report['contributions']['arguments'] == 3


def test_a_statement_pending_in_explore_stays_in(admin_client, review, polis):
    polis.pending = {HIDDEN}
    assert _listed(_get(admin_client, _preview_url(review, '?mode=final'))) == [1, 2, 3]


def test_what_is_hidden_in_the_informed_round_stays_out(admin_client, review, polis):
    polis.hidden, polis.informed_hidden = {HIDDEN}, {TIDS[1]}
    assert _listed(_get(admin_client, _preview_url(review, '?mode=final'))) == [3]


@pytest.mark.parametrize('unreadable', [EXPLORE, INFORMED])
def test_publishing_stops_when_either_round_cannot_be_read(
    admin_client, review, polis, unreadable,
):
    polis.unreadable = {unreadable}
    assert _publish(admin_client, review).status_code == 503
    db.session.refresh(review)
    assert review.active is True and review.closed_at is None
    assert review.report_filter_snapshot is None
    assert PublishedReport.query.count() == 0
    # The final preview shows what Publish would do now, so it stops as well.
    assert admin_client.get(_preview_url(review, '?mode=final')).status_code == 503

    polis.unreadable = set()
    assert _publish(admin_client, review).status_code == 201


def test_a_published_report_changes_only_when_regenerated(admin_client, review, polis):
    assert _publish(admin_client, review).status_code == 201
    published = _get(admin_client, RESULTS)
    polis.hidden = {HIDDEN}
    assert _get(admin_client, RESULTS) == published
    # A regeneration that cannot read the hidden statements leaves it as it was.
    for unreadable in (EXPLORE, INFORMED):
        polis.unreadable = {unreadable}
        assert admin_client.post(f'{RESULTS}/regeneration').status_code == 503
        assert _get(admin_client, RESULTS) == published
    polis.unreadable = set()
    assert admin_client.post(f'{RESULTS}/regeneration').status_code == 200
    _assert_left_out(_get(admin_client, RESULTS))


def test_a_report_published_before_this_rule_keeps_its_statements(admin_client, review, polis):
    """No stored copy, and a snapshot that knew only the informed round: still as published."""
    assert _publish(admin_client, review).status_code == 201
    PublishedReport.query.delete()
    review.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': []}
    db.session.commit()
    polis.hidden = {HIDDEN}
    assert _listed(_get(admin_client, RESULTS)) == [1, 2, 3]


def test_arguments_of_a_statement_outside_the_informed_round_are_not_counted(
    admin_client, review, polis,
):
    db.session.add(FeaturedStatement(
        conversation_id=review.id, polis_statement_id=4, statement_text='Text 4',
        confirmed_by_admin=True, arguments=[Argument(side='pro', body='Argument 4')],
    ))
    db.session.commit()
    report = _get(admin_client, _preview_url(review, '?mode=final'))
    assert _listed(report) == [1, 2, 3]
    assert report['contributions']['arguments'] == 3


def test_without_an_informed_vote_the_argument_count_follows_the_explore_round(
    admin_client, review, polis,
):
    review.phase_route = 'no_informed_vote'
    review.phase6_polis_conversation_id = None
    # One more argument on another statement, so that the two rounds' ids give other counts.
    other = FeaturedStatement.query.filter_by(polis_statement_id=1).one()
    db.session.add(Argument(featured_statement_id=other.id, side='con', body='Argument 1b'))
    db.session.commit()
    polis.hidden = {HIDDEN}
    report = _get(admin_client, _preview_url(review, '?mode=final'))
    _assert_left_out(report)
    assert report['contributions']['arguments'] == 3
