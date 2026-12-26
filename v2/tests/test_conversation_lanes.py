"""Tests for participant-facing dashboard bucketing (#253)."""

from datetime import datetime

import pytest

from unittest.mock import patch

from db import (Argument, ArgumentSideState, ArgumentVote, Conversation,
                FeaturedStatement, Participation, db)
from services.conversation_lanes import classify_joined_conversation


@pytest.fixture
def joined_conversation(conversation, participant):
    db.session.add(Participation(
        participant_id=participant.id,
        conversation_id=conversation.id,
        pseudonym='lane-fox',
    ))
    db.session.commit()
    return conversation


@pytest.mark.parametrize(
    ('values', 'expected'),
    [
        ({'active': False, 'paused': False, 'phases': {'closed'},
          'statements_remaining': None}, 'archived'),
        ({'active': True, 'paused': True, 'phases': {'submission'},
          'statements_remaining': 4}, 'inactive'),
        ({'active': True, 'paused': False, 'phases': {'preparation'},
          'statements_remaining': None}, 'inactive'),
        ({'active': True, 'paused': False, 'phases': {'submission'},
          'statements_remaining': 0}, 'caught_up'),
        ({'active': True, 'paused': False, 'phases': {'submission'},
          'statements_remaining': 2}, 'needs_attention'),
        ({'active': True, 'paused': False, 'phases': {'argument_mapping'},
          'statements_remaining': 0}, 'needs_attention'),
        # #519: Arguments and the informed opinion have their own completion signal.
        ({'active': True, 'paused': False, 'phases': {'argument_mapping'},
          'statements_remaining': None, 'arguments_done': True}, 'caught_up'),
        ({'active': True, 'paused': False, 'phases': {'argument_mapping'},
          'statements_remaining': None, 'arguments_done': False}, 'needs_attention'),
        ({'active': True, 'paused': False, 'phases': {'informed_voting'},
          'statements_remaining': None, 'informed_done': True}, 'caught_up'),
        ({'active': True, 'paused': False, 'phases': {'informed_voting'},
          'statements_remaining': None, 'informed_done': None}, 'needs_attention'),
        # Two action phases open: caught up only when both are done.
        ({'active': True, 'paused': False, 'phases': {'submission', 'argument_mapping'},
          'statements_remaining': 0, 'arguments_done': False}, 'needs_attention'),
        ({'active': True, 'paused': False, 'phases': {'submission', 'argument_mapping'},
          'statements_remaining': 2, 'arguments_done': True}, 'needs_attention'),
        ({'active': True, 'paused': False, 'phases': {'submission', 'argument_mapping'},
          'statements_remaining': 0, 'arguments_done': True}, 'caught_up'),
        ({'active': True, 'paused': False, 'phases': {'argument_mapping', 'informed_voting'},
          'statements_remaining': None, 'arguments_done': True,
          'informed_done': False}, 'needs_attention'),
    ],
)
def test_classify_joined_conversation(values, expected):
    assert classify_joined_conversation(**values) == expected


def _lanes(client):
    resp = client.get('/api/v1/conversations')
    assert resp.status_code == 200
    return resp.get_json()['data']['groups']


def _slugs(groups, lane):
    return [c['slug'] for c in groups[lane]]


def _entry(groups, lane, slug):
    return next(c for c in groups[lane] if c['slug'] == slug)


def test_joined_paused_conversation_is_not_presented_as_active(
    auth_client, joined_conversation,
):
    joined_conversation.paused = True
    joined_conversation.phase_submission = True
    db.session.commit()

    groups = _lanes(auth_client)

    assert _slugs(groups, 'inactive') == ['test-conv']
    assert _entry(groups, 'inactive', 'test-conv')['title'] == 'Test Conversation'
    assert _slugs(groups, 'needsAttention') == []


def test_joined_participant_with_no_explore_votes_left_is_caught_up(
    auth_client, joined_conversation,
):
    joined_conversation.phase_submission = True
    db.session.commit()

    from unittest.mock import patch

    with patch(
        'app.PolisServerClient.get_statements_remaining_bulk',
        return_value={joined_conversation.polis_id: 0},
    ):
        groups = _lanes(auth_client)

    assert _slugs(groups, 'caughtUp') == ['test-conv']
    entry = _entry(groups, 'caughtUp', 'test-conv')
    assert entry['title'] == 'Test Conversation'
    assert entry['participantState'] == 'caught_up'


def test_joined_participant_with_explore_work_needs_attention(
    auth_client, joined_conversation,
):
    joined_conversation.phase_submission = True
    db.session.commit()

    from unittest.mock import patch

    with patch(
        'app.PolisServerClient.get_statements_remaining_bulk',
        return_value={joined_conversation.polis_id: 3},
    ):
        groups = _lanes(auth_client)

    assert _slugs(groups, 'needsAttention') == ['test-conv']
    entry = _entry(groups, 'needsAttention', 'test-conv')
    assert entry['participantState'] == 'needs_attention'
    assert entry['statementsRemaining'] == 3          # the "3 to vote" the page showed


def test_dashboard_shows_scheduled_transition_target_and_semantic_time(
    auth_client, joined_conversation,
):
    joined_conversation.phase_submission = True
    joined_conversation.scheduled_transition_at = datetime(2026, 8, 20, 14, 30)
    joined_conversation.scheduled_transition_target = 'argument_mapping'
    db.session.commit()

    groups = _lanes(auth_client)

    # The page rendered "Next: Arguments" inside a <time datetime=...> the client
    # localised. The label and the machine-readable UTC instant are the server's
    # half of that; the <time> element and data-local-datetime hook are the SPA's.
    scheduled = _entry(groups, 'needsAttention', 'test-conv')['scheduledTransition']
    assert scheduled['target'] == 'argument_mapping'
    assert scheduled['targetLabel'] == 'Arguments'
    assert scheduled['at'] == '2026-08-20T14:30:00Z'


# ── #519: caught up in the Arguments and informed-opinion phases ─────────────────

def _featured(conversation, n, phase6_tid=None):
    item = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=n,
                             statement_text=f'Synthetic statement {n}',
                             confirmed_by_admin=True, phase6_polis_statement_id=phase6_tid)
    db.session.add(item)
    db.session.commit()
    return item


def _argument(featured, side, body, pseudonym='someone-else', hidden=False):
    argument = Argument(featured_statement_id=featured.id, side=side, body=body,
                        proposer_pseudonym=pseudonym, hidden=hidden)
    db.session.add(argument)
    db.session.commit()
    return argument


def _skip(participant, featured, side):
    db.session.add(ArgumentSideState(participant_id=participant.id,
                                     featured_statement_id=featured.id, side=side,
                                     argument_order=[], skipped=True))
    db.session.commit()


def _state(client, slug='test-conv'):
    groups = _lanes(client)
    for lane in ('needsAttention', 'caughtUp', 'inactive', 'archived'):
        if slug in _slugs(groups, lane):
            return lane
    return None


def test_arguments_done_on_every_featured_statement_is_caught_up(
    auth_client, joined_conversation, participant,
):
    joined_conversation.phase_argument_mapping = True
    db.session.commit()
    first = _featured(joined_conversation, 1)
    _argument(first, 'pro', 'My own synthetic reason', pseudonym='lane-fox')
    assert _state(auth_client) == 'needsAttention'      # the against side is still open

    _skip(participant, first, 'con')
    assert _state(auth_client) == 'caughtUp'

    # Something new appears: a second featured statement moves it back.
    _featured(joined_conversation, 2)
    assert _state(auth_client) == 'needsAttention'


def test_arguments_prioritising_left_is_not_caught_up(
    auth_client, joined_conversation, participant,
):
    joined_conversation.phase_argument_mapping = True
    joined_conversation.argument_vote_data = {'K': 2}
    db.session.commit()
    featured = _featured(joined_conversation, 1)
    _skip(participant, featured, 'pro')
    _skip(participant, featured, 'con')
    assert _state(auth_client) == 'caughtUp'            # nothing to prioritise yet

    # A third visible argument opens prioritising on that side (more than K=2).
    pro = [_argument(featured, 'pro', f'Synthetic reason {n}', pseudonym=f'writer-{n}')
           for n in range(3)]
    _argument(featured, 'con', 'A hidden synthetic reason', hidden=True)
    assert _state(auth_client) == 'needsAttention'

    db.session.add(ArgumentVote(argument_id=pro[0].id, participant_id=participant.id))
    db.session.commit()
    assert _state(auth_client) == 'needsAttention'      # one of two chosen
    db.session.add(ArgumentVote(argument_id=pro[1].id, participant_id=participant.id))
    db.session.commit()
    assert _state(auth_client) == 'caughtUp'


def test_arguments_without_featured_statements_need_attention(
    auth_client, joined_conversation,
):
    joined_conversation.phase_argument_mapping = True
    db.session.commit()
    assert _state(auth_client) == 'needsAttention'


def _informed(conversation):
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'phase6conv1'
    db.session.commit()


def _answered(tids):
    return patch('app.PolisServerClient.get_voted_statements_for_participants',
                 side_effect=lambda zinvite, subjects, **_: {s: set(tids) for s in subjects if s})


def test_informed_vote_on_every_featured_statement_is_caught_up(
    app, auth_client, joined_conversation,
):
    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    _informed(joined_conversation)
    _featured(joined_conversation, 1, phase6_tid=11)
    _featured(joined_conversation, 2, phase6_tid=12)
    _featured(joined_conversation, 3)                   # no phase-6 card: not votable

    with _answered({11}):
        assert _state(auth_client) == 'needsAttention'
    with _answered({11, 12}):
        assert _state(auth_client) == 'caughtUp'

    # A new featured statement moves it back.
    _featured(joined_conversation, 4, phase6_tid=14)
    with _answered({11, 12}):
        assert _state(auth_client) == 'needsAttention'


def test_informed_vote_unknown_is_not_caught_up(app, auth_client, joined_conversation):
    _informed(joined_conversation)
    _featured(joined_conversation, 1, phase6_tid=11)

    # Without a bound subject nothing can be looked up.
    app.config['PARTICIAPI_SUB_SECRET'] = ''
    with _answered({11}):
        assert _state(auth_client) == 'needsAttention'

    # The lookup fails.
    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    with patch('app.PolisServerClient.get_voted_statements_for_participants',
               return_value=None):
        assert _state(auth_client) == 'needsAttention'


def test_informed_reads_stop_after_the_first_failure(
    app, auth_client, joined_conversation, participant,
):
    """One Polis read per informed-phase consultation runs inside the home page load.
    After the first one fails the rest are skipped, and none is called caught up."""
    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    _informed(joined_conversation)
    _featured(joined_conversation, 1, phase6_tid=11)
    second = Conversation(slug='test-conv-2', polis_id='abc1234568', title='Second',
                          active=True, access_policy='public', phase_informed_voting=True,
                          phase6_polis_conversation_id='phase6conv2')
    db.session.add(second)
    db.session.commit()
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=second.id, pseudonym='lane-owl'))
    db.session.commit()
    _featured(second, 1, phase6_tid=21)

    with patch('app.PolisServerClient.get_voted_statements_for_participants',
               return_value=None) as read:
        groups = _lanes(auth_client)
    assert read.call_count == 1
    assert read.call_args.kwargs['timeout_ms'] > 0
    assert set(_slugs(groups, 'needsAttention')) >= {'test-conv', 'test-conv-2'}
    assert _slugs(groups, 'caughtUp') == []


def test_two_open_action_phases_are_caught_up_only_when_both_are_done(
    app, auth_client, joined_conversation, participant,
):
    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    joined_conversation.phase_argument_mapping = True
    _informed(joined_conversation)
    featured = _featured(joined_conversation, 1, phase6_tid=11)
    _skip(participant, featured, 'pro')
    _skip(participant, featured, 'con')

    with _answered(set()):
        assert _state(auth_client) == 'needsAttention'  # arguments done, informed not
    with _answered({11}):
        assert _state(auth_client) == 'caughtUp'

    for n in range(3):
        _argument(featured, 'pro', f'Synthetic reason {n}', pseudonym=f'writer-{n}')
    with _answered({11}):
        assert _state(auth_client) == 'needsAttention'  # informed done, prioritising open


def test_hidden_featured_card_needs_no_argument_or_vote_for_caught_up(
    app, auth_client, joined_conversation, participant,
):
    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    joined_conversation.phase_argument_mapping = True
    _informed(joined_conversation)
    visible = _featured(joined_conversation, 1, phase6_tid=11)
    _featured(joined_conversation, 2, phase6_tid=12)
    for side in ('pro', 'con'):
        _skip(participant, visible, side)
    with _answered({11}), patch('app.PolisServerClient.get_hidden_statement_ids') as hidden:
        hidden.return_value = {joined_conversation.polis_id: {2}}
        assert _state(auth_client) == 'caughtUp'
        hidden.assert_called_once_with([joined_conversation.polis_id])
        hidden.return_value = {}
        assert _state(auth_client) == 'needsAttention'


def test_task_counts_reuse_known_progress_and_never_tell_a_blocked_person_to_vote(
    app, auth_client, joined_conversation, participant,
):
    from db import ConversationBan

    app.config['PARTICIAPI_SUB_SECRET'] = 'lane-subject-secret'
    joined_conversation.phase_submission = joined_conversation.phase_argument_mapping = True
    _informed(joined_conversation)
    _featured(joined_conversation, 1, phase6_tid=11)
    second = _featured(joined_conversation, 2, phase6_tid=12)
    for side in ('pro', 'con'):
        _skip(participant, second, side)
        for i in range(3):
            _argument(second, side, f'Point {i}', pseudonym=f'{side}-{i}')
    with patch('app.PolisServerClient.get_statements_remaining_bulk',
               return_value={joined_conversation.polis_id: 7}), _answered({11}):
        row = _entry(_lanes(auth_client), 'needsAttention', joined_conversation.slug)
        assert row['tasks'] == {'explore': 7, 'rate': 1, 'contribute': 1, 'informed': 1}
        db.session.add(ConversationBan(conversation_id=joined_conversation.id,
                                      participant_id=participant.id))
        db.session.commit()
        assert _entry(_lanes(auth_client), 'needsAttention', joined_conversation.slug)['tasks'] == {}


def test_unknown_progress_does_not_invent_task_counts(auth_client, joined_conversation):
    _informed(joined_conversation)
    with patch('app.PolisServerClient.get_voted_statements_for_participants', return_value=None):
        assert _entry(_lanes(auth_client), 'needsAttention', joined_conversation.slug)['tasks'] == {}
