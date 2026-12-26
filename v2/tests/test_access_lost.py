"""Joined, access lost (#405 part c): the process is read-only for that person.

Someone who joined and then lost access (an invitation withdrawn, or a stored
not-eligible canivote verdict) reads the process as a participant: the workspace,
About, Explore, the arguments and the informed vote load. Every action is refused with
the gating type's reason, as the shared ``access_required`` refusal. This follows the
ban precedent (``allow_banned_read``), without its wording or records. Voucher accounts
are out of scope: #514 logs them out where a withdrawn code is found.

canivote is faked through ``services.eligibility.requests.get``; nothing reaches the
network. The wiki-based case uses a stored, fresh not-eligible verdict.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from db import (Argument, ArgumentSideState, ContentFlag, Conversation, ConversationBan,
                ConversationInvite, EligibilityVerdict, FeaturedStatement, Participation,
                VoucherBatch, VoucherCode, db)
from services.identity import create_voucher_participant
from tests.conftest import CONSENTED, login

POLICY = 'nlwiki-stemprocedure'
SLUG = 'lost-access'
REQUEST_TEXT = 'Write to the organizers on the project talk page.'
REASONS = {
    'invite_only': 'access-invite-required',
    'wiki_based': 'access-wiki-ineligible',
}


def _response(payload=None, *, status=200, cookies=None):
    response = MagicMock()
    response.status_code = status
    response.ok = status < 400
    response.content = b'{}' if payload is not None else b''
    response.json.return_value = payload or {}
    response.cookies = cookies or {}
    response.headers = {}
    return response


def _not_eligible(url, params=None, headers=None, timeout=None):
    """canivote's answer if it were asked: never eligible. The stored verdict is fresh,
    so a read should not ask at all."""
    return _response({'verdict': 'not_eligible', 'policy': POLICY, 'criteria': [
        {'metric': 'edit_count', 'passed': False,
         'required': {'value': 100, 'display': '100 edits'},
         'observed': {'value': 21, 'display': '21 edits'}},
    ]})


@pytest.fixture(params=('invite_only', 'wiki_based'))
def lost(request, app, participant):
    """A consultation in every participant phase, joined by ``participant``, who has
    since lost access in the given gating type."""
    gating = request.param
    conv = Conversation(
        slug=SLUG, polis_id='lost123456', title='Lost access', active=True,
        access_policy='invite_only', gated=True, gating_type=gating,
        eligibility_event_id=POLICY if gating == 'wiki_based' else None,
        intro_text='What this consultation is about.',
        access_request_text=REQUEST_TEXT,
        phase_submission=True, phase_argument_mapping=True, phase_informed_voting=True,
        phase6_polis_conversation_id='lostphase6', argument_vote_data={'K': 2},
    )
    db.session.add(conv)
    db.session.flush()
    participation = Participation(**CONSENTED, participant_id=participant.id,
                                  conversation_id=conv.id, pseudonym='quiet-heron')
    featured = FeaturedStatement(
        conversation_id=conv.id, polis_statement_id=7, phase6_polis_statement_id=57,
        statement_text='A featured statement.', confirmed_by_admin=True,
    )
    db.session.add_all([participation, featured])
    db.session.flush()
    others = [Argument(featured_statement_id=featured.id, side='pro', body=f'Pro {index}')
              for index in range(3)]
    db.session.add_all(others)
    db.session.flush()
    # Contributed, so prioritization is open: a refusal there is the access check's.
    db.session.add_all([
        ArgumentSideState(participant_id=participant.id, featured_statement_id=featured.id,
                          side=side, skipped=True,
                          argument_order=[item.id for item in others] if side == 'pro' else [])
        for side in ('pro', 'con')
    ])
    if gating == 'wiki_based':
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add(EligibilityVerdict(
            participant_id=participant.id, policy_id=POLICY, verdict='not_eligible',
            failed_rules=[{'index': 0, 'metric': 'edit_count'}], unmeasured_rules=[],
            checked_at=now, attempted_at=now,
        ))
        app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    db.session.commit()
    with patch('services.eligibility.requests.get', side_effect=_not_eligible) as canivote:
        yield {'conv': conv, 'gating': gating, 'featured': featured, 'others': others,
               'participation': participation, 'canivote': canivote}


def _client(app, participant):
    client = app.test_client()
    login(client, participant.mw_username)
    return client


def _assert_access_lost_refusal(response, gating):
    assert response.status_code == 403, response.get_data(as_text=True)
    error = response.get_json()['error']
    assert error['code'] == 'access_required'
    assert error['details']['viewer'] == 'access_lost'
    assert error['details']['gatingType'] == gating
    assert error['details']['reason'] == REASONS[gating]


# ── Reads load read-only ──────────────────────────────────────────────────────

def test_the_workspace_loads_with_the_access_lost_notice(app, participant, lost):
    client = _client(app, participant)

    response = client.get(f'/api/v1/conversations/{SLUG}/workspace')

    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()['data']
    assert data['viewer'] == {'state': 'participant', 'pseudonym': 'quiet-heron'}
    assert data['descriptionHtml'] == '<p>What this consultation is about.</p>'
    assert data['accessLost'] == {
        'gatingType': lost['gating'],
        'reason': REASONS[lost['gating']],
        'requestText': REQUEST_TEXT,
    }
    assert data['capabilities']['participate'] is False
    # The tick cannot be saved while access is lost, so it is not asked for.
    assert data['practiceConsent'] is None
    assert [tab['key'] for tab in data['tabs']] == ['informed-voting', 'arguments', 'vote']
    lost['canivote'].assert_not_called()


def test_a_participant_with_access_gets_no_access_lost_field(app, participant, lost):
    _restore_access(app, participant, lost)
    client = _client(app, participant)

    data = client.get(f'/api/v1/conversations/{SLUG}/workspace').get_json()['data']

    assert data['accessLost'] is None
    assert data['capabilities']['participate'] is True


def test_about_shows_the_introduction(app, participant, lost):
    client = _client(app, participant)

    with patch('app._polis_server_client', return_value=None):
        response = client.get(f'/api/v1/conversations/{SLUG}/about')

    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()['data']
    assert data['descriptionHtml'] == '<p>What this consultation is about.</p>'
    assert data['pseudonym'] == 'quiet-heron'


def test_explore_loads_read_only(app, participant, lost):
    client = _client(app, participant)

    with (
        patch('app.polis_http.post', return_value=_response(
            {'csrf_token': 'csrf'}, cookies={'session': 'cookie'})),
        patch('app.polis_http.get', side_effect=[
            _response({'7': {'id': 7, 'text': 'A statement to read'}}),
            _response({'votes': [], 'statements': []}),
        ]),
    ):
        response = client.get(f'/api/v1/conversations/{SLUG}/explore')

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()['data']['currentStatement']['text'] == 'A statement to read'


def test_arguments_load_read_only(app, participant, lost):
    client = _client(app, participant)

    with patch('app._statement_text_map', return_value={}):
        response = client.get(f'/api/v1/conversations/{SLUG}/arguments')

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()['data']['featuredStatements']


def test_the_informed_vote_loads_read_only(app, participant, lost):
    client = _client(app, participant)

    with (
        patch('app.polis_http.post', return_value=_response(
            {'csrf_token': 'csrf'}, cookies={'session': 'cookie'})),
        patch('app.polis_http.get', return_value=_response({'votes': [], 'statements': []})),
    ):
        response = client.get(f'/api/v1/conversations/{SLUG}/informed-voting')

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()['data']['cards']


def test_the_moderation_log_loads(app, participant, lost):
    client = _client(app, participant)

    response = client.get(f'/api/v1/conversations/{SLUG}/moderation-log')

    assert response.status_code == 200, response.get_data(as_text=True)


@pytest.mark.parametrize('path', ('intermediate-results', 'results', 'outputs/report'))
def test_results_are_not_refused_for_access(app, participant, lost, path):
    """These answer by their own timing rules (409 before a round ends), not by access."""
    client = _client(app, participant)

    response = client.get(f'/api/v1/conversations/{SLUG}/{path}')

    assert response.status_code != 403, response.get_data(as_text=True)


def test_the_identity_reveal_page_loads_but_the_reveal_is_refused(app, participant, lost):
    conv = lost['conv']
    conv.active = False
    conv.closed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.session.commit()
    client = _client(app, participant)

    page = client.get(f'/api/v1/conversations/{SLUG}/identity-reveal')
    reveal = client.post(f'/api/v1/conversations/{SLUG}/identity-reveal',
                         json={'confirm': True})

    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.get_json()['data']['pseudonym'] == 'quiet-heron'
    _assert_access_lost_refusal(reveal, lost['gating'])
    db.session.refresh(lost['participation'])
    assert lost['participation'].public_username is None


# ── Every action is refused with the access reason ────────────────────────────

def _writes(lost):
    featured = lost['featured'].id
    argument = lost['others'][0].id
    return [
        ('put', f'/api/v1/conversations/{SLUG}/statements/7/vote',
         {'json': {'choice': 'agree'}}),
        ('post', f'/api/v1/conversations/{SLUG}/statements',
         {'json': {'text': 'A new statement I typed.'},
          'headers': {'Idempotency-Key': '0d4b6b2e-6c7f-4f55-9a43-3a3f1b7f9d10'}}),
        ('put', f'/api/v1/conversations/{SLUG}/featured-statements/{featured}/informed-vote',
         {'json': {'choice': 'agree'}}),
        ('post', f'/api/v1/conversations/{SLUG}/featured-statements/{featured}/arguments',
         {'json': {'side': 'con', 'body': 'An argument I typed.'}}),
        ('put', f'/api/v1/conversations/{SLUG}/featured-statements/{featured}/contributions/con/skip',
         {}),
        ('put', f'/api/v1/conversations/{SLUG}/arguments/{argument}/priority',
         {'json': {'selected': True}}),
        ('post', f'/api/v1/conversations/{SLUG}/flags',
         {'json': {'contentType': 'argument', 'targetId': argument, 'category': 'other',
                   'detail': 'Why I flag it.'}}),
        ('post', f'/api/v1/conversations/{SLUG}/practice-consent', {'json': {'consent': True}}),
        ('post', f'/api/v1/conversations/{SLUG}/participation',
         {'json': {'pseudonym': 'other-name', 'consent': True}}),
    ]


def test_every_action_is_refused_with_the_access_reason(app, participant, lost):
    client = _client(app, participant)
    arguments_before = Argument.query.count()

    with (
        patch('app.polis_http.post') as upstream_post,
        patch('app.polis_http.put') as upstream_put,
        patch('app.polis_http.get') as upstream_get,
    ):
        for method, path, kwargs in _writes(lost):
            response = getattr(client, method)(path, **kwargs)
            _assert_access_lost_refusal(response, lost['gating'])

    upstream_post.assert_not_called()
    upstream_put.assert_not_called()
    upstream_get.assert_not_called()
    assert Argument.query.count() == arguments_before
    assert ContentFlag.query.count() == 0
    assert ArgumentSideState.query.filter_by(skipped=False).count() == 0
    # Not a ban: no ban record, nothing for the public moderation log.
    assert ConversationBan.query.count() == 0
    lost['canivote'].assert_not_called()


# ── Access comes back ─────────────────────────────────────────────────────────

def _restore_access(app, participant, lost):
    if lost['gating'] == 'invite_only':
        db.session.add(ConversationInvite(conversation_id=lost['conv'].id,
                                          mw_username=participant.mw_username,
                                          mw_user_id=participant.mw_user_id))
    else:
        verdict = EligibilityVerdict.query.filter_by(participant_id=participant.id).one()
        verdict.verdict = 'eligible'
        verdict.failed_rules = []
    db.session.commit()


def test_regaining_access_lifts_the_refusal(app, participant, lost):
    _restore_access(app, participant, lost)
    client = _client(app, participant)

    response = client.post(
        f'/api/v1/conversations/{SLUG}/featured-statements/{lost["featured"].id}/arguments',
        json={'side': 'con', 'body': 'An argument I typed.'},
    )

    assert response.status_code == 201, response.get_data(as_text=True)


# ── Out of scope: voucher accounts and unknown answers stay refused ───────────

def test_a_voucher_account_whose_code_was_withdrawn_reads_nothing(app, conversation):
    """#514 logs such an account out; part c does not make its process readable."""
    conversation.gated, conversation.gating_type = True, 'voucher'
    conversation.phase_submission = True
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    account = create_voucher_participant(conversation_id=conversation.id, xid='v' * 64)
    db.session.add(account)
    db.session.flush()
    db.session.add_all([
        VoucherCode(batch_id=batch.id, code_hmac='x' * 64, participant_id=account.id,
                    status='revoked'),
        Participation(**CONSENTED, participant_id=account.id,
                      conversation_id=conversation.id, pseudonym='quiet-otter'),
    ])
    db.session.commit()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['xid'] = account.xid

    with patch('app.polis_http.get') as upstream_get:
        response = client.get(f'/api/v1/conversations/{conversation.slug}/explore')

    assert response.status_code == 403
    details = response.get_json()['error']['details']
    assert details['viewer'] == 'access_lost'
    assert details['reason'] == 'access-voucher-revoked'
    upstream_get.assert_not_called()


def test_a_wiki_check_that_could_not_decide_is_not_read_only(app, participant, lost):
    """Unknown is never lost access: with no verdict at all, nothing is readable."""
    if lost['gating'] != 'wiki_based':
        pytest.skip('wiki-based only')
    EligibilityVerdict.query.delete()
    db.session.commit()
    lost['canivote'].side_effect = lambda *a, **k: _response(status=502)
    client = _client(app, participant)

    response = client.get(f'/api/v1/conversations/{SLUG}/workspace')

    assert response.status_code == 403
    details = response.get_json()['error']['details']
    assert details['viewer'] == 'refused'
    assert details['certainty'] == 'temporary'


def test_access_loss_keeps_previous_arguments_and_preferences_in_the_same_order(lost, participant):
    """Stopping further action is separate from changing earlier results (#407)."""
    from app import _attach_report_arguments
    from db import ArgumentVote

    card = lost['featured']
    original = Argument(featured_statement_id=card.id, side='con', body='Earlier proposal',
                        proposer_pseudonym='quiet-heron')
    supported = lost['others'][-1]
    db.session.add_all([original, ArgumentVote(argument=supported, participant_id=participant.id)])
    db.session.commit()
    report = {'statements': [{'fs_id': card.id}]}
    _attach_report_arguments(report, per_side=1)
    assert report['statements'][0]['arguments'] == {
        'pro': [supported.body], 'con': [original.body],
    }
