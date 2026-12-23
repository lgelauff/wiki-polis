"""Username linking opens when participation ends (#770 point 2, owner D1, 2026-12-22).

Linking opens at the moment participation ends (the move into the Report phase, by any
route), runs beside the team's review, and stays open until 30 days after publication.
Consultations published before this change keep their timeline: a 30-day wait after
publication, then a 30-day window (``linking_opens_at`` is empty for them).
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import app as app_module
from db import Conversation, FeaturedStatement, Participation, db
from services.identity_reveal import (
    REVEAL_WINDOW_DAYS, build_reveal_context, mark_participation_ended,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
END = '/api/v1/admin/conversations/{}/participation-end'
PHASES = '/api/v1/admin/conversations/{}/phases'
REVEAL = '/api/v1/conversations/test-conv/identity-reveal'
WORKSPACE = '/api/v1/conversations/test-conv/workspace'


def _conv(**fields):
    return Conversation(slug='x', polis_id='p', title='t', access_policy='public', **fields)


# ── The timeline itself ──────────────────────────────────────────────────────

def test_linking_is_open_in_the_report_window_before_publication():
    conv = _conv(active=True, linking_opens_at=NOW - timedelta(days=2))

    ctx = build_reveal_context(conv, Participation(), now=NOW)

    assert ctx['kind'] == 'fromParticipationEnd'
    assert ctx['state'] == 'open'
    assert ctx['opens_at'] == NOW - timedelta(days=2)
    # Not published: no closing date yet, so no countdown.
    assert ctx['closed_at'] is None and ctx['closes_at'] is None
    assert ctx['countdown_target_iso'] is None
    assert ctx['days_left'] is None


def test_after_publication_linking_stays_open_for_the_window_then_expires():
    published = NOW - timedelta(days=REVEAL_WINDOW_DAYS - 1)
    conv = _conv(active=False, linking_opens_at=published - timedelta(days=5),
                 closed_at=published)

    open_ctx = build_reveal_context(conv, Participation(), now=NOW)
    expired = build_reveal_context(conv, Participation(), now=NOW + timedelta(days=2))

    assert open_ctx['state'] == 'open'
    assert open_ctx['closes_at'] == published + timedelta(days=REVEAL_WINDOW_DAYS)
    assert open_ctx['countdown_target_iso'] == open_ctx['closes_at'].isoformat()
    assert open_ctx['days_left'] == 1
    assert expired['state'] == 'expired'


def test_a_new_consultation_published_today_is_open_at_once_and_a_legacy_one_waits():
    new = _conv(active=False, closed_at=NOW, linking_opens_at=NOW - timedelta(hours=1))
    legacy = _conv(active=False, closed_at=NOW)

    assert build_reveal_context(new, Participation(), now=NOW)['state'] == 'open'
    legacy_ctx = build_reveal_context(legacy, Participation(), now=NOW)
    assert legacy_ctx['kind'] == 'waitAfterPublication'
    assert legacy_ctx['state'] == 'pending'


def test_no_timeline_while_participation_is_still_running():
    assert build_reveal_context(_conv(active=True), Participation(), now=NOW) is None


def test_a_linked_participant_reads_revealed_in_either_kind():
    conv = _conv(active=True, linking_opens_at=NOW)
    assert build_reveal_context(
        conv, Participation(public_username='Someone'), now=NOW,
    )['state'] == 'revealed'


# ── The moment is recorded once, never for a closed legacy row ──────────────

def test_the_moment_is_set_once_and_never_on_a_legacy_published_row():
    running = _conv(active=True)
    mark_participation_ended(running, now=NOW)
    mark_participation_ended(running, now=NOW + timedelta(days=3))
    assert running.linking_opens_at == NOW

    legacy = _conv(active=False, closed_at=NOW - timedelta(days=90))
    mark_participation_ended(legacy, now=NOW)
    assert legacy.linking_opens_at is None


def _in_phase(conversation, route, flag):
    conversation.phase_route = route
    setattr(conversation, flag, True)
    db.session.add(FeaturedStatement(
        conversation_id=conversation.id, polis_statement_id=1, confirmed_by_admin=True,
    ))
    db.session.commit()


def test_ending_participation_early_opens_linking(admin_client, conversation):
    _in_phase(conversation, 'default_7', 'phase_cleanup')

    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        response = admin_client.post(END.format(conversation.id),
                                     json={'phaseRoute': 'no_informed_vote'})

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.closed_at is None
    assert conversation.linking_opens_at is not None


def test_every_guided_or_scheduled_move_into_report_opens_linking(conversation):
    conversation.phase_informed_voting = True
    db.session.commit()
    stages = {stage['key']: stage for stage in app_module._phase_sequence_for(conversation)}

    app_module._apply_phase_transition(conversation, {
        'source': stages['informed_voting'], 'target': stages['public_results'],
    })

    assert conversation.linking_opens_at is not None


def test_a_move_between_earlier_phases_does_not_open_linking(conversation):
    conversation.phase_submission = True
    db.session.commit()
    stages = {stage['key']: stage for stage in app_module._phase_sequence_for(conversation)}

    app_module._apply_phase_transition(conversation, {
        'source': stages['submission'], 'target': stages['featured_selection'],
    })

    assert conversation.linking_opens_at is None


def test_advanced_controls_turning_report_on_open_linking(admin_client, conversation):
    with patch('app.PolisServerClient.set_vis_type', return_value=True):
        response = admin_client.put(PHASES.format(conversation.id),
                                    json={'activeKeys': ['public_results']})

    assert response.status_code == 200, response.get_json()
    db.session.refresh(conversation)
    assert conversation.linking_opens_at is not None


def test_publishing_records_the_moment_when_nothing_did_before(app, conversation):
    conversation.phase_public_results = True
    db.session.commit()

    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])):
        app_module._publish_final_report(conversation)

    assert conversation.linking_opens_at is not None
    assert conversation.linking_opens_at <= conversation.closed_at


# ── Participants can link in the Report window ───────────────────────────────

def _join(participant, conversation):
    participation = Participation(
        participant_id=participant.id, conversation_id=conversation.id, pseudonym='quiet-otter',
    )
    db.session.add(participation)
    db.session.commit()
    return participation


def test_a_participant_can_link_in_the_report_window_before_publication(
    auth_client, participant, conversation,
):
    conversation.phase_public_results = True
    conversation.linking_opens_at = datetime.now(timezone.utc) - timedelta(hours=1)
    participation = _join(participant, conversation)

    read = auth_client.get(REVEAL)
    linked = auth_client.post(REVEAL, json={'confirm': True})

    assert read.status_code == 200, read.get_json()
    data = read.get_json()['data']
    assert data['state'] == 'open'
    assert data['capabilities'] == {'revealIdentity': True}
    assert data['timeline']['kind'] == 'fromParticipationEnd'
    assert data['timeline']['closedAt'] is None and data['timeline']['closesAt'] is None
    assert data['timeline']['nextBoundaryAt'] is None
    assert linked.status_code == 201, linked.get_json()
    db.session.refresh(participation)
    assert participation.public_username == 'testuser'


def test_linking_is_refused_while_participation_runs(auth_client, participant, conversation):
    conversation.phase_informed_voting = True
    db.session.commit()
    participation = _join(participant, conversation)

    response = auth_client.post(REVEAL, json={'confirm': True})

    assert response.status_code == 409
    db.session.refresh(participation)
    assert participation.public_username is None


@pytest.mark.parametrize('opened', [True, False])
def test_the_workspace_shows_the_timeline_once_participation_has_ended(
    auth_client, participant, conversation, opened,
):
    conversation.phase_public_results = True
    if opened:
        conversation.linking_opens_at = datetime.now(timezone.utc) - timedelta(hours=1)
    _join(participant, conversation)

    with patch('app.PolisServerClient.get_statements', return_value=([], [], [])):
        response = auth_client.get(WORKSPACE)

    assert response.status_code == 200, response.get_json()
    reveal = response.get_json()['data']['reveal']
    if opened:
        assert reveal['kind'] == 'fromParticipationEnd'
        assert reveal['state'] == 'open'
        assert reveal['closedAt'] is None and reveal['closesAt'] is None
    else:
        assert reveal is None
