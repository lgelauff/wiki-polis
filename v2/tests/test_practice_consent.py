"""A participation without a consent record is asked the tick once, before its next
contribution (#518, Q73).

A practice (demo) conversation creates its participation without the join page, and a row
from before #517 joined without the tick, so the consent tick that grants the CC0 licence
is asked in the conversation itself. The server refuses every contribution write from a
participation without it, with the error code `consent_required`, and records the tick in
#517's columns on the participation.
"""
import hashlib
from unittest.mock import MagicMock, patch

import pytest
from flask import g

import i18n
from db import (Argument, ArgumentSideState, ArgumentVote, CommandReceipt, ContentFlag,
                Conversation,
                FeaturedStatement, Participant, Participation, db)
from services.participations import (CONSENT_MESSAGE_KEY, CONSENT_MESSAGE_KEY_VOUCHER,
                                     PracticeConsentRequired, practice_consent_key,
                                     record_practice_consent, require_practice_consent)
from tests.conftest import particiapi_state

SLUG = 'practice-conv'


def _version(key):
    text = i18n.resolve(key, i18n.SOURCE_LOCALE)
    return f'{key}@{hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]}'


def _response(payload=None, *, status=200, cookies=None):
    response = MagicMock()
    response.status_code = status
    response.ok = status < 400
    response.content = b'{}' if payload is not None else b''
    response.json.return_value = payload or {}
    response.cookies = cookies or {}
    return response


@pytest.fixture
def practice(app):
    conv = Conversation(
        slug=SLUG, polis_id='prac123456', title='Practice', active=True,
        access_policy='demo', phase_submission=True, phase_argument_mapping=True,
        phase_informed_voting=True, phase6_polis_conversation_id='prac6round',
        argument_vote_data={'K': 2},
    )
    db.session.add(conv)
    db.session.commit()
    return conv


@pytest.fixture
def featured(practice):
    fs = FeaturedStatement(
        conversation_id=practice.id, polis_statement_id=42,
        phase6_polis_statement_id=52, statement_text='Featured', confirmed_by_admin=True,
    )
    db.session.add(fs)
    db.session.commit()
    return fs


@pytest.fixture
def practice_part(participant, practice):
    """A practice participation made before #518: no consent recorded."""
    part = Participation(
        participant_id=participant.id, conversation_id=practice.id,
        pseudonym='demo-0000aaaa', eligibility_status='not_required',
    )
    db.session.add(part)
    db.session.commit()
    return part


def _seed_args(fs, side, n):
    for i in range(n):
        db.session.add(Argument(featured_statement_id=fs.id, proposer_pseudonym=None,
                                body=f'Seed {i}', side=side))
    db.session.commit()
    return Argument.query.filter_by(featured_statement_id=fs.id, side=side).all()


def _tick(client):
    return client.post(f'/api/v1/conversations/{SLUG}/practice-consent', json={'consent': True})


def _writes(fs, argument_id):
    base = f'/api/v1/conversations/{SLUG}'
    return {
        'vote': ('put', f'{base}/statements/7/vote', {'json': {'choice': 'agree'}}),
        'statement': ('post', f'{base}/statements', {
            'json': {'text': 'A new statement.'},
            'headers': {'Idempotency-Key': 'practice-statement-1'},
        }),
        'informed-vote': ('put', f'{base}/featured-statements/{fs.id}/informed-vote',
                          {'json': {'choice': 'agree'}}),
        'argument': ('post', f'{base}/featured-statements/{fs.id}/arguments',
                     {'json': {'side': 'pro', 'body': 'A reason.'}}),
        'skip': ('put', f'{base}/featured-statements/{fs.id}/contributions/con/skip', {}),
        'priority': ('put', f'{base}/arguments/{argument_id}/priority',
                     {'json': {'selected': True}}),
        'flag-argument': ('post', f'{base}/flags', {'json': {
            'contentType': 'argument', 'targetId': argument_id, 'category': 'off_topic',
        }}),
        'flag-statement': ('post', f'{base}/flags', {'json': {
            'contentType': 'statement', 'targetId': 7, 'category': 'off_topic',
        }}),
    }


WRITE_PATHS = ['vote', 'statement', 'informed-vote', 'argument', 'skip', 'priority',
               'flag-argument', 'flag-statement']


@pytest.mark.parametrize('path', WRITE_PATHS)
def test_each_contribution_write_is_refused_without_the_tick(
    auth_client, practice, featured, practice_part, participant, path,
):
    args = _seed_args(featured, 'pro', 3)
    method, url, kwargs = _writes(featured, args[0].id)[path]
    with (
        patch('app.polis_http.get') as get,
        patch('app.polis_http.post') as post,
        patch('app.polis_http.put') as put,
    ):
        response = getattr(auth_client, method)(url, **kwargs)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'consent_required'
    # Refused before anything reached the voting service or the database.
    get.assert_not_called()
    post.assert_not_called()
    put.assert_not_called()
    assert Argument.query.filter_by(proposer_pseudonym=practice_part.pseudonym).count() == 0
    assert ArgumentSideState.query.count() == 0
    assert ArgumentVote.query.count() == 0
    assert ContentFlag.query.count() == 0
    # The statement gate runs before its idempotency reservation, so a refusal leaves no
    # receipt that would replay or block the same key after the tick.
    assert CommandReceipt.query.count() == 0
    db.session.refresh(practice_part)
    assert practice_part.consent_at is None


def test_argument_skip_priority_and_flag_are_accepted_after_the_tick(
    auth_client, practice, featured, practice_part, participant,
):
    assert _tick(auth_client).status_code == 200
    args = _seed_args(featured, 'pro', 3)
    writes = _writes(featured, args[0].id)

    for path, expected in (('argument', 201), ('skip', 200), ('priority', 200),
                           ('flag-argument', 201)):
        method, url, kwargs = writes[path]
        response = getattr(auth_client, method)(url, **kwargs)
        assert response.status_code == expected, (path, response.get_json())

    assert Argument.query.filter_by(proposer_pseudonym=practice_part.pseudonym).count() == 1
    assert ArgumentVote.query.filter_by(participant_id=participant.id).count() == 1
    assert ContentFlag.query.filter_by(participant_id=participant.id).count() == 1


def test_statement_flag_is_accepted_after_the_tick(
    auth_client, practice, featured, practice_part, participant,
):
    assert _tick(auth_client).status_code == 200
    method, url, kwargs = _writes(featured, 0)['flag-statement']
    with patch('app._statement_text_map', return_value={7: 'Vote on this'}):
        response = getattr(auth_client, method)(url, **kwargs)
    assert response.status_code == 201
    assert ContentFlag.query.filter_by(participant_id=participant.id,
                                       content_type='statement').count() == 1


def test_explore_vote_is_accepted_after_the_tick(
    auth_client, practice, featured, practice_part,
):
    assert _tick(auth_client).status_code == 200
    with auth_client.session_transaction() as browser_session:
        browser_session['particiapi_api_sessions'] = {
            str(practice.id): particiapi_state('existing-cookie', 'existing-csrf'),
        }
    method, url, kwargs = _writes(featured, 0)['vote']
    with (
        patch('app.polis_http.post'),
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'Vote on this'}}),
            _response({'votes': [3], 'statements': []}),
        ]),
        patch('app.polis_http.put', return_value=_response({})) as put,
    ):
        response = getattr(auth_client, method)(url, **kwargs)
    assert response.status_code == 200
    assert put.call_args.kwargs['json'] == {'value': -1}


def test_informed_vote_is_accepted_after_the_tick(
    auth_client, practice, featured, practice_part,
):
    assert _tick(auth_client).status_code == 200
    with auth_client.session_transaction() as browser_session:
        browser_session['phase6_api_sessions'] = {
            str(practice.id): particiapi_state('phase6-cookie', 'phase6-csrf'),
        }
    method, url, kwargs = _writes(featured, 0)['informed-vote']
    with patch('app.polis_http.put', return_value=_response({})) as put:
        response = getattr(auth_client, method)(url, **kwargs)
    assert response.status_code == 200
    put.assert_called_once()


def test_statement_passes_the_consent_gate_after_the_tick(
    auth_client, practice, featured, practice_part,
):
    """Past the gate, the next step runs: here the moderation-policy check, made to fail."""
    from services.admin_statements import ModerationPolicyVerificationUnavailable
    assert _tick(auth_client).status_code == 200
    method, url, kwargs = _writes(featured, 0)['statement']
    with patch('app._ensure_statement_moderation_policy',
               side_effect=ModerationPolicyVerificationUnavailable('down')) as policy:
        response = getattr(auth_client, method)(url, **kwargs)
    policy.assert_called_once()
    assert response.get_json()['error']['code'] == 'upstream_unavailable'


def test_the_tick_is_asked_once_and_recorded_with_the_key_shown(
    auth_client, practice, practice_part,
):
    before = auth_client.get(f'/api/v1/conversations/{SLUG}/workspace').get_json()['data']
    assert before['practiceConsent'] == {'messageKey': CONSENT_MESSAGE_KEY}

    first = _tick(auth_client)
    assert first.status_code == 200
    assert first.get_json()['data']['recorded'] is True
    db.session.refresh(practice_part)
    recorded_at = practice_part.consent_at
    assert recorded_at is not None
    assert practice_part.consent_version == _version(CONSENT_MESSAGE_KEY)

    after = auth_client.get(f'/api/v1/conversations/{SLUG}/workspace').get_json()['data']
    assert after['practiceConsent'] is None

    again = _tick(auth_client)
    assert again.status_code == 200
    assert again.get_json()['data']['recorded'] is False
    db.session.refresh(practice_part)
    assert practice_part.consent_at == recorded_at
    assert practice_part.consent_version == _version(CONSENT_MESSAGE_KEY)


def test_a_practice_guest_is_shown_and_recorded_against_the_code_account_text(client, practice):
    workspace = client.get(f'/api/v1/conversations/{SLUG}/workspace')
    assert workspace.status_code == 200
    assert workspace.get_json()['data']['practiceConsent'] == {
        'messageKey': CONSENT_MESSAGE_KEY_VOUCHER,
    }
    # The fixture's app context outlives one request, so drop the identity the first
    # request cached in g (production has a fresh g per request).
    g.pop('participant', None)
    assert _tick(client).status_code == 200
    part = Participation.query.filter_by(conversation_id=practice.id).one()
    assert part.participant.is_demo
    assert part.consent_version == _version(CONSENT_MESSAGE_KEY_VOUCHER)


def test_a_code_account_gets_the_code_account_text(app):
    from db import ACCOUNT_KIND_VOUCHER
    voucher = Participant(mw_user_id=None, mw_username=None, xid='v' * 64,
                          account_kind=ACCOUNT_KIND_VOUCHER)
    wikimedia = Participant(mw_user_id=4242, mw_username='Someone', xid='w' * 64)
    assert practice_consent_key(voucher) == CONSENT_MESSAGE_KEY_VOUCHER
    assert practice_consent_key(wikimedia) == CONSENT_MESSAGE_KEY


@pytest.mark.parametrize('body', [{}, {'consent': False}, {'consent': 'true'}, {'consent': 1},
                                  {'consent': True, 'extra': 1}, None])
def test_the_tick_endpoint_needs_an_explicit_true(auth_client, practice, practice_part, body):
    response = auth_client.post(f'/api/v1/conversations/{SLUG}/practice-consent', json=body)
    assert response.status_code == 400
    db.session.refresh(practice_part)
    assert practice_part.consent_at is None


def _real_argument_setup(participant, conversation, **consent):
    conversation.phase_argument_mapping = True
    part = Participation(participant_id=participant.id, conversation_id=conversation.id,
                         pseudonym='real-otter', **consent)
    fs = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=1,
                           confirmed_by_admin=True)
    db.session.add_all([part, fs])
    db.session.commit()
    return part, fs


def test_a_real_conversation_row_without_a_consent_record_is_asked_anew(
    auth_client, participant, conversation,
):
    """A row from before #517, or one carried over from practice, has no consent record.
    What it contributed stands; it is asked once, before its next contribution (Q73)."""
    part, fs = _real_argument_setup(participant, conversation)
    url = f'/api/v1/conversations/test-conv/featured-statements/{fs.id}/arguments'
    body = {'side': 'pro', 'body': 'A reason.'}

    workspace = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert workspace['practiceConsent'] == {'messageKey': CONSENT_MESSAGE_KEY}
    refused = auth_client.post(url, json=body)
    assert refused.status_code == 409
    assert refused.get_json()['error']['code'] == 'consent_required'
    assert Argument.query.count() == 0

    tick = auth_client.post('/api/v1/conversations/test-conv/practice-consent',
                            json={'consent': True})
    assert tick.status_code == 200
    db.session.refresh(part)
    assert part.consent_version == _version(CONSENT_MESSAGE_KEY)
    assert auth_client.post(url, json=body).status_code == 201


def test_a_real_conversation_row_with_a_consent_record_is_not_asked_again(
    auth_client, participant, conversation,
):
    from datetime import datetime, timezone
    _part, fs = _real_argument_setup(
        participant, conversation, consent_at=datetime.now(timezone.utc),
        consent_version=_version(CONSENT_MESSAGE_KEY),
    )
    workspace = auth_client.get('/api/v1/conversations/test-conv/workspace').get_json()['data']
    assert workspace['practiceConsent'] is None
    response = auth_client.post(
        f'/api/v1/conversations/test-conv/featured-statements/{fs.id}/arguments',
        json={'side': 'pro', 'body': 'A reason.'},
    )
    assert response.status_code == 201


def test_service_refuses_and_records(practice, practice_part):
    with pytest.raises(PracticeConsentRequired):
        require_practice_consent(practice, practice_part)
    assert record_practice_consent(conversation=practice, participation=practice_part,
                                   consent=True) is True
    require_practice_consent(practice, practice_part)
    assert record_practice_consent(conversation=practice, participation=practice_part,
                                   consent=True) is False


def test_service_fails_closed_without_a_participation(practice, conversation):
    """In practice, a write that reaches the gate with no participation is refused too."""
    with pytest.raises(PracticeConsentRequired):
        require_practice_consent(practice, None)
    require_practice_consent(conversation, None)
