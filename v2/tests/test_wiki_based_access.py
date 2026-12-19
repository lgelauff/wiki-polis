"""Wiki-based access in the shared check (#406 part b).

canivote is faked through ``services.eligibility.requests.get``: each test chooses the
verdict per username and counts the calls. Nothing reaches the network. The clock is
fixed through ``services.eligibility._now``.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, Conversation, ConversationInvite,
                EligibilityVerdict, Participant, Participation, db)
from services.access import check_access
from tests.conftest import _xid, login

BASE = 'https://canivote.example'
POLICY = 'nlwiki-stemprocedure'
UPSTREAM = 'services.eligibility.requests.get'
CLOCK = 'services.eligibility._now'
DAY1 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
DAY2 = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)


class FakeCanivote:
    """A stand-in for canivote's ``GET /check``: one answer per username, or a failure."""

    def __init__(self, default='eligible'):
        self.default = default
        self.answers = {}
        self.calls = []
        # Set to answer every refusal with these criteria instead of the one edit count.
        self.criteria = None

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append(params['user'])
        answer = self.answers.get(params['user'], self.default)
        if isinstance(answer, Exception):
            raise answer
        resp = MagicMock()
        resp.headers = {}
        if answer == 'failure':
            resp.status_code = 502
            return resp
        resp.status_code = 200
        criteria = [] if answer == 'no_such_account' else [
            {'metric': 'edit_count',
             'passed': None if answer == 'indeterminate' else answer == 'eligible',
             'required': {'value': 100, 'display': '100 edits'},
             'observed': {'value': 21, 'display': '21 edits'}},
        ]
        if self.criteria is not None and answer != 'eligible':
            criteria = self.criteria
        verdict = 'not_eligible' if answer == 'no_such_account' else answer
        resp.json.return_value = {'verdict': verdict, 'policy': POLICY, 'criteria': criteria}
        return resp


EDITS_RULE = {'metric': 'edit_count', 'wiki': 'nl.wikipedia.org', 'operator': 'more_than',
              'value': 100}
BLOCKED_RULE = {'metric': 'is_blocked', 'wiki': 'nl.wikipedia.org', 'operator': 'is',
                'value': False}
FIRST_EDIT_RULE = {'metric': 'time_since_first_edit', 'wiki': 'nl.wikipedia.org',
                   'operator': 'at_least', 'value': {'amount': 2, 'unit': 'weeks'}}


@pytest.fixture
def canivote(app, monkeypatch):
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    fake = FakeCanivote()
    # canivote's GET /policies (#529 reads the rules from it), as fetch_policies returns
    # it; `fake.policy_rules` is the raw list, in canivote's order.
    fake.policy_rules = [EDITS_RULE]
    fake.policy_fetches = []

    def fetch(base_url, *, user_agent, get=None):
        fake.policy_fetches.append(base_url)
        shown = []  # as fetch_policies shows them: each rule once
        for rule in fake.policy_rules:
            if rule not in shown:
                shown.append(rule)
        return [{'id': POLICY, 'title': 'Stemprocedure', 'wiki': 'nl.wikipedia.org',
                 'rules': shown, 'raw_rules': list(fake.policy_rules), 'sources': []}]

    from services import eligibility_policies
    monkeypatch.setattr(eligibility_policies, 'fetch_policies', fetch)
    with patch(UPSTREAM, side_effect=fake):
        yield fake


@pytest.fixture
def wiki_conv(app):
    conv = Conversation(slug='wiki-conv', polis_id='wiki123456', title='Wiki', active=True,
                        access_policy='invite_only', gated=True, gating_type='wiki_based',
                        eligibility_event_id=POLICY)
    db.session.add(conv)
    db.session.commit()
    return conv


def _join(participant, conv):
    part = Participation(participant_id=participant.id, conversation_id=conv.id,
                         pseudonym=f'p-{participant.id}')
    db.session.add(part)
    db.session.commit()
    return part


def _check(conv, participant, **kw):
    return check_access(conv, participant, **kw)


# ── Each verdict, joined and not joined ───────────────────────────────────────

# verdict -> (allowed, reason, certainty, viewer if joined); not joined is always 'refused'.
VERDICTS = {
    'eligible': (True, None, 'known', None),
    'not_eligible': (False, 'access-wiki-ineligible', 'known', 'access_lost'),
    'no_such_account': (False, 'access-wiki-ineligible', 'known', 'access_lost'),
    'indeterminate': (False, 'access-could-not-confirm', 'inconclusive', 'refused'),
    'failure': (False, 'access-could-not-confirm', 'temporary', 'refused'),
}


@pytest.mark.parametrize('joined', (True, False), ids=('joined', 'not-joined'))
@pytest.mark.parametrize('verdict', VERDICTS)
def test_each_verdict_gives_the_expected_decision(
    app, canivote, wiki_conv, participant, verdict, joined,
):
    canivote.default = verdict
    if joined:
        _join(participant, wiki_conv)

    # Not joined: as on the entry page, the one place such a person is checked.
    decision = _check(wiki_conv, participant, live_check=not joined)

    allowed, reason, certainty, joined_viewer = VERDICTS[verdict]
    assert decision.allowed is allowed
    assert decision.reason == reason
    assert decision.certainty == certainty
    if allowed:
        assert decision.viewer is None
    else:
        assert decision.viewer == (joined_viewer if joined else 'refused')
    assert canivote.calls == [participant.mw_username]


def test_joined_before_the_policy_then_not_eligible_on_the_first_visit_is_access_lost(
    app, client, canivote, participant,
):
    """The staging acceptance case of 2026-10-16: joined an open consultation, the
    organizer then set wiki-based access with a policy; the next day's first visit finds
    the account not eligible."""
    conv = Conversation(slug='wiki-conv', polis_id='wiki123456', title='Wiki', active=True,
                        access_policy='public')
    db.session.add(conv)
    db.session.commit()
    _join(participant, conv)
    conv.access_policy, conv.gated, conv.gating_type = 'invite_only', True, 'wiki_based'
    conv.eligibility_event_id = POLICY
    db.session.commit()
    canivote.default = 'not_eligible'
    login(client, participant.mw_username)

    # Read-only from here (#405 part c): the workspace loads with the notice, and an
    # action is refused with the wiki-based reason.
    response = client.get('/api/v1/conversations/wiki-conv/workspace')
    assert response.status_code == 200
    assert response.get_json()['data']['accessLost']['reason'] == 'access-wiki-ineligible'

    action = client.post('/api/v1/conversations/wiki-conv/practice-consent',
                         json={'consent': True})
    assert action.status_code == 403
    error = action.get_json()['error']
    assert error['code'] == 'access_required'
    assert error['details']['viewer'] == 'access_lost'
    assert error['details']['reason'] == 'access-wiki-ineligible'
    assert canivote.calls == [participant.mw_username]


# ── Reuse and the UTC day ─────────────────────────────────────────────────────

def test_an_eligible_verdict_is_reused_until_midnight_utc_and_checked_again_after(
    app, canivote, wiki_conv, participant,
):
    _join(participant, wiki_conv)
    late = datetime(2026, 12, 3, 23, 59, tzinfo=timezone.utc)
    with patch(CLOCK, return_value=late):
        assert _check(wiki_conv, participant).allowed is True
    with patch(CLOCK, return_value=late + timedelta(seconds=59)):
        assert _check(wiki_conv, participant).allowed is True
    assert len(canivote.calls) == 1

    with patch(CLOCK, return_value=late + timedelta(minutes=1, seconds=1)):
        assert _check(wiki_conv, participant).allowed is True
    assert len(canivote.calls) == 2


# ── Answer 3: a failed re-check keeps a joined person's last verdict ──────────

def test_a_failed_recheck_keeps_a_joined_persons_last_verdict(
    app, canivote, wiki_conv, participant,
):
    _join(participant, wiki_conv)
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant).allowed is True

    canivote.default = 'failure'
    with patch(CLOCK, return_value=DAY2):
        kept = _check(wiki_conv, participant)
    assert kept.allowed is True
    assert len(canivote.calls) == 2

    # No new call before retry_at (60 s); still admitted on yesterday's verdict.
    with patch(CLOCK, return_value=DAY2 + timedelta(seconds=30)):
        assert _check(wiki_conv, participant).allowed is True
    assert len(canivote.calls) == 2

    with patch(CLOCK, return_value=DAY2 + timedelta(seconds=61)):
        assert _check(wiki_conv, participant).allowed is True
    assert len(canivote.calls) == 3


def test_a_failed_check_with_no_verdict_is_not_admitted_and_not_access_lost(
    app, canivote, wiki_conv, participant,
):
    canivote.default = requests.Timeout('timed out')

    decision = _check(wiki_conv, participant, live_check=True)

    assert decision.allowed is False
    assert decision.viewer == 'refused'
    assert decision.certainty == 'temporary'
    assert len(canivote.calls) == 1


def test_a_joined_person_with_no_verdict_is_not_admitted_when_canivote_fails(
    app, canivote, wiki_conv, participant,
):
    _join(participant, wiki_conv)
    canivote.default = 'failure'

    decision = _check(wiki_conv, participant)

    assert decision.allowed is False
    assert decision.viewer == 'refused'
    assert decision.reason == 'access-could-not-confirm'


# ── Who is never sent to canivote ─────────────────────────────────────────────

@pytest.mark.parametrize('joined', (True, False), ids=('joined', 'not-joined'))
def test_an_invited_account_is_admitted_without_a_call(
    app, canivote, wiki_conv, participant, joined,
):
    canivote.default = 'not_eligible'
    db.session.add(ConversationInvite(conversation_id=wiki_conv.id,
                                      mw_username=participant.mw_username,
                                      mw_user_id=participant.mw_user_id))
    db.session.commit()
    if joined:
        _join(participant, wiki_conv)

    decision = _check(wiki_conv, participant, live_check=True)

    assert decision.allowed is True
    assert canivote.calls == []


def test_access_code_and_practice_accounts_are_never_sent(app, canivote, wiki_conv):
    code = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=wiki_conv.id,
                       xid='c' * 64)
    demo = Participant(mw_user_id=-1_000_000_406, mw_username='Demo-guest-406',
                       xid='d' * 64, is_demo=True)
    db.session.add_all([code, demo])
    db.session.commit()

    for account in (code, demo):
        _join(account, wiki_conv)
        decision = _check(wiki_conv, account, live_check=True)
        assert decision.allowed is False
        assert decision.reason == 'access-wiki-ineligible'
    assert canivote.calls == []


def test_without_a_policy_or_a_checker_nobody_is_admitted_and_nothing_is_sent(
    app, canivote, wiki_conv, participant,
):
    _join(participant, wiki_conv)
    app.config['ACCOUNT_ELIGIBILITY_URL'] = ''
    assert _check(wiki_conv, participant).reason == 'access-check-not-running'

    wiki_conv.eligibility_event_id = None
    db.session.commit()
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    decision = _check(wiki_conv, participant)
    assert (decision.allowed, decision.reason) == (False, 'access-policy-not-configured')
    assert canivote.calls == []


def test_without_a_checker_a_joined_person_keeps_the_stored_verdict(
    app, canivote, wiki_conv, participant, caplog,
):
    """An empty ACCOUNT_ELIGIBILITY_URL answers from the stored verdicts instead of
    locking everyone out, and says so in the log once."""
    _join(participant, wiki_conv)
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant).allowed is True
    app.config['ACCOUNT_ELIGIBILITY_URL'] = ''

    with patch(CLOCK, return_value=DAY2):
        first = _check(wiki_conv, participant)
        second = _check(wiki_conv, participant)

    assert (first.allowed, second.allowed) == (True, True)
    assert len(canivote.calls) == 1
    missing = [r for r in caplog.records if 'ACCOUNT_ELIGIBILITY_URL' in r.getMessage()]
    assert len(missing) == 1


def test_without_a_checker_a_fresh_stored_verdict_serves_the_entry_page(
    app, canivote, wiki_conv, participant,
):
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
        app.config['ACCOUNT_ELIGIBILITY_URL'] = ''
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    assert len(canivote.calls) == 1


def test_a_verdict_pruned_mid_call_does_not_fail_the_entry_page(
    app, client, canivote, wiki_conv, participant,
):
    """Another request's 30-day prune deleting the row in use is no 500 (StaleDataError)."""
    answer = canivote.__call__

    def pruned_meanwhile(url, params=None, headers=None, timeout=None):
        db.session.execute(EligibilityVerdict.__table__.delete())
        return answer(url, params=params, headers=headers, timeout=timeout)

    login(client, participant.mw_username)
    with patch(UPSTREAM, side_effect=pruned_meanwhile):
        response = client.get('/api/v1/conversations/wiki-conv/participation-entry')

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()['data']['state'] == 'join'


def test_after_canivote_fails_for_one_account_another_is_not_sent_in_the_wait(
    app, canivote, wiki_conv, participant,
):
    other = Participant(mw_user_id=4343, mw_username='waiting-user', xid=_xid(4343))
    db.session.add(other)
    db.session.commit()
    canivote.answers[participant.mw_username] = 'failure'

    with patch(CLOCK, return_value=DAY1):
        _check(wiki_conv, participant, live_check=True)
    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        held = _check(wiki_conv, other, live_check=True)
    assert canivote.calls == [participant.mw_username]
    assert (held.allowed, held.reason, held.certainty) == (
        False, 'access-could-not-confirm', 'temporary')

    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=61)):
        assert _check(wiki_conv, other, live_check=True).allowed is True
    assert canivote.calls == [participant.mw_username, 'waiting-user']


# ── R11: a closed consultation never asks ─────────────────────────────────────

def test_a_closed_consultation_answers_a_former_participant_from_the_last_verdict(
    app, client, canivote, wiki_conv, participant,
):
    _join(participant, wiki_conv)
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant).allowed is True
    wiki_conv.closed_at, wiki_conv.active, wiki_conv.paused = DAY1.replace(tzinfo=None), False, False
    db.session.commit()
    canivote.default = 'not_eligible'

    with patch(CLOCK, return_value=DAY2 + timedelta(days=200)):
        assert _check(wiki_conv, participant).allowed is True
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    assert canivote.calls == [participant.mw_username]


def test_a_closed_consultation_sends_no_username_from_any_route(
    app, client, canivote, wiki_conv, participant,
):
    wiki_conv.closed_at, wiki_conv.active, wiki_conv.paused = DAY1.replace(tzinfo=None), False, False
    db.session.commit()
    login(client, participant.mw_username)

    for path in ('participation-entry', 'pseudonym-suggestions', 'workspace', 'about'):
        client.get(f'/api/v1/conversations/wiki-conv/{path}')
    client.post('/api/v1/conversations/wiki-conv/participation',
                json={'consent': True, 'pseudonym': 'calm-otter'})

    assert canivote.calls == []


def test_the_overview_makes_no_call(app, client, canivote, wiki_conv, participant):
    _join(participant, wiki_conv)
    login(client, participant.mw_username)

    response = client.get('/api/v1/conversations')

    assert response.status_code == 200
    assert canivote.calls == []


def test_a_signed_in_non_participant_opening_about_makes_no_call(
    app, client, canivote, wiki_conv, participant,
):
    login(client, participant.mw_username)

    response = client.get('/api/v1/conversations/wiki-conv/about')

    assert response.status_code == 403
    assert response.get_json()['error']['details']['viewer'] == 'refused'
    assert canivote.calls == []
    assert EligibilityVerdict.query.count() == 0


@pytest.mark.parametrize('page', ('workspace', 'about'))
def test_a_signed_in_non_participant_is_told_the_check_has_not_run(
    app, client, canivote, wiki_conv, participant, page,
):
    """Not "try again in a few minutes": that read never asks, so waiting would never
    help. Its own reason lets the refusal point to the entry page, where the check runs."""
    login(client, participant.mw_username)

    response = client.get(f'/api/v1/conversations/wiki-conv/{page}')

    assert response.status_code == 403
    details = response.get_json()['error']['details']
    assert (details['viewer'], details['reason']) == ('refused', 'access-not-checked-yet')
    assert canivote.calls == []


def test_a_stored_refusal_still_answers_a_non_participant_s_read(
    app, client, canivote, wiki_conv, participant,
):
    canivote.default = 'not_eligible'
    login(client, participant.mw_username)
    client.get('/api/v1/conversations/wiki-conv/participation-entry')

    response = client.get('/api/v1/conversations/wiki-conv/workspace')

    assert response.get_json()['error']['details']['reason'] == 'access-wiki-ineligible'
    assert len(canivote.calls) == 1


def test_a_fresh_stored_verdict_serves_a_non_participant_s_about_without_a_call(
    app, client, canivote, wiki_conv, participant,
):
    login(client, participant.mw_username)
    assert client.get('/api/v1/conversations/wiki-conv/participation-entry').status_code == 200
    assert len(canivote.calls) == 1

    response = client.get('/api/v1/conversations/wiki-conv/about')

    assert response.status_code != 403
    assert len(canivote.calls) == 1


# ── The join ──────────────────────────────────────────────────────────────────

def test_the_entry_page_and_the_join_share_one_call(
    app, client, canivote, wiki_conv, participant,
):
    login(client, participant.mw_username)

    entry = client.get('/api/v1/conversations/wiki-conv/participation-entry')
    joined = client.post('/api/v1/conversations/wiki-conv/participation',
                         json={'consent': True, 'pseudonym': 'calm-otter'})

    assert entry.status_code == 200
    assert joined.status_code == 201, joined.get_data(as_text=True)
    assert canivote.calls == [participant.mw_username]


def test_a_not_eligible_account_cannot_join(app, client, canivote, wiki_conv, participant):
    canivote.default = 'not_eligible'
    login(client, participant.mw_username)

    joined = client.post('/api/v1/conversations/wiki-conv/participation',
                         json={'consent': True, 'pseudonym': 'calm-otter'})

    assert joined.status_code == 403
    assert joined.get_json()['error']['details']['reason'] == 'access-wiki-ineligible'
    assert Participation.query.count() == 0
    assert canivote.calls == [participant.mw_username]


def test_an_invited_account_joins_without_a_call(app, client, canivote, wiki_conv, participant):
    canivote.default = 'not_eligible'
    db.session.add(ConversationInvite(conversation_id=wiki_conv.id,
                                      mw_username=participant.mw_username,
                                      mw_user_id=participant.mw_user_id))
    db.session.commit()
    login(client, participant.mw_username)

    entry = client.get('/api/v1/conversations/wiki-conv/participation-entry')
    joined = client.post('/api/v1/conversations/wiki-conv/participation',
                         json={'consent': True, 'pseudonym': 'calm-otter'})

    assert entry.status_code == 200
    assert joined.status_code == 201, joined.get_data(as_text=True)
    assert canivote.calls == []


# ── #433: the entry page decides before the pseudonym form ───────────────────

ENTRY = '/api/v1/conversations/wiki-conv/participation-entry'
SUGGESTIONS = '/api/v1/conversations/wiki-conv/pseudonym-suggestions'

# verdict -> (reason, certainty) of the refusal the entry page returns instead of the form.
ENTRY_REFUSALS = {
    'not_eligible': ('access-wiki-ineligible', 'known'),
    'no_such_account': ('access-wiki-ineligible', 'known'),
    'indeterminate': ('access-could-not-confirm', 'inconclusive'),
    'failure': ('access-could-not-confirm', 'temporary'),
}


@pytest.mark.parametrize('verdict', ENTRY_REFUSALS)
def test_an_account_canivote_does_not_admit_gets_the_refusal_not_the_join_form(
    app, client, canivote, wiki_conv, participant, verdict,
):
    canivote.default = verdict
    login(client, participant.mw_username)

    entry = client.get(ENTRY)
    suggestions = client.get(SUGGESTIONS)

    assert entry.status_code == 200
    data = entry.get_json()['data']
    reason, certainty = ENTRY_REFUSALS[verdict]
    # The refusal shape of #405, never the join state with its pseudonyms.
    assert data['state'] == 'invite_denied'
    assert (data['viewer'], data['reason'], data['certainty']) == ('refused', reason, certainty)
    assert 'pseudonyms' not in data
    assert suggestions.status_code == 409
    assert Participation.query.count() == 0
    # The suggestions request answers from the entry page's verdict (reused, or inside
    # the retry wait after a failure): canivote is asked once.
    assert canivote.calls == [participant.mw_username]


def test_an_eligible_account_gets_the_join_form(
    app, client, canivote, wiki_conv, participant,
):
    login(client, participant.mw_username)

    entry = client.get(ENTRY)

    assert entry.status_code == 200
    data = entry.get_json()['data']
    assert data['state'] == 'join'
    assert data['pseudonyms']
    assert canivote.calls == [participant.mw_username]


# verdict -> (gap between the loads, entry state). A refusal or an indeterminate answer is
# reused for an hour and eligible until midnight UTC; after a failed call the next call
# waits at least 60 s (retry_at and the shared wait), so its second load comes 30 s later.
REPEAT_LOADS = {
    'eligible': (timedelta(minutes=30), 'join'),
    'not_eligible': (timedelta(minutes=30), 'invite_denied'),
    'indeterminate': (timedelta(minutes=30), 'invite_denied'),
    'failure': (timedelta(seconds=30), 'invite_denied'),
}


@pytest.mark.parametrize('verdict', REPEAT_LOADS)
def test_two_entry_page_loads_on_one_day_make_one_call(
    app, client, canivote, wiki_conv, participant, verdict,
):
    canivote.default = verdict
    gap, state = REPEAT_LOADS[verdict]
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=DAY1):
        first = client.get(ENTRY).get_json()['data']['state']
    with patch(CLOCK, return_value=DAY1 + gap):
        second = client.get(ENTRY).get_json()['data']['state']

    assert first == second == state
    assert canivote.calls == [participant.mw_username]


# ── Answer 2b: only wiki-based access checks a policy ─────────────────────────

def test_an_open_consultation_with_a_policy_makes_no_call_and_joins(
    app, client, canivote, conversation, participant,
):
    canivote.default = 'not_eligible'
    conversation.eligibility_event_id = POLICY
    db.session.commit()
    login(client, participant.mw_username)

    entry = client.get('/api/v1/conversations/test-conv/participation-entry')
    joined = client.post('/api/v1/conversations/test-conv/participation',
                         json={'consent': True, 'pseudonym': 'calm-otter'})

    assert entry.status_code == 200
    assert joined.status_code == 201, joined.get_data(as_text=True)
    assert canivote.calls == []


def _settings_body(conversation, **overrides):
    body = {
        'title': conversation.title, 'introMarkdown': '', 'outroMarkdown': '',
        'gated': False, 'gatingType': None, 'announce': False, 'information': False,
        'resultsShared': False, 'showUsernames': False, 'accessRequestText': None,
        'eligibilityEventId': POLICY, 'eligibilityLabel': 'Stemgerechtigd',
        'recommendationTier': 'medium',
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize(('gated', 'gating_type', 'kept'), (
    (False, None, False),
    (True, 'invite_only', False),
    (True, 'voucher', False),
    (True, 'wiki_based', True),
), ids=('open', 'invite_only', 'voucher', 'wiki_based'))
def test_a_save_keeps_the_policy_only_under_wiki_based_access(
    admin_client, conversation, canivote_policies, gated, gating_type, kept,
):
    conversation.eligibility_event_id = POLICY
    conversation.eligibility_label = 'Stemgerechtigd'
    db.session.commit()

    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, gated=gated, gatingType=gating_type),
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.refresh(conversation)
    assert conversation.eligibility_event_id == (POLICY if kept else None)
    assert conversation.eligibility_label == ('Stemgerechtigd' if kept else None)


def test_a_legacy_gated_row_with_no_provider_keeps_its_policy(
    admin_client, conversation, canivote_policies,
):
    """Migrated public+event rows are gated with no provider; a title save must
    not drop the policy that tells the organizer what to choose."""
    conversation.gated, conversation.gating_type = True, None
    conversation.eligibility_event_id = POLICY
    db.session.commit()

    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, title='New title', gated=True, gatingType=None),
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.refresh(conversation)
    assert conversation.eligibility_event_id == POLICY


def test_a_participant_of_another_account_is_checked_by_its_own_username(
    app, canivote, wiki_conv, participant,
):
    other = Participant(mw_user_id=4242, mw_username='other-user', xid=_xid(4242))
    db.session.add(other)
    db.session.commit()
    canivote.answers['other-user'] = 'not_eligible'
    _join(participant, wiki_conv)
    _join(other, wiki_conv)

    assert _check(wiki_conv, participant).allowed is True
    assert _check(wiki_conv, other).allowed is False
    assert canivote.calls == [participant.mw_username, 'other-user']


# ── #529: the refusal says which rule, and when the check runs again ─────────

def _criterion(metric, passed):
    return {'metric': metric, 'passed': passed,
            'required': {'value': 1, 'display': 'required prose'},
            'observed': {'value': 21, 'display': '21 edits observed'}}


# canivote's nlwiki list: is_blocked twice (platform, then policy), so every later rule sits
# one place further on than in the deduplicated list the console shows.
NLWIKI_RAW = [{'metric': 'has_global_account', 'operator': 'is', 'value': True},
              BLOCKED_RULE, BLOCKED_RULE, FIRST_EDIT_RULE, EDITS_RULE]


@pytest.mark.parametrize(('failed', 'shown'), (
    ({4}, [EDITS_RULE]),
    ({3}, [FIRST_EDIT_RULE]),
    ({1, 2}, [BLOCKED_RULE]),
), ids=('edits-after-duplicate', 'first-edit', 'duplicate-once'))
def test_a_not_eligible_entry_names_only_the_rules_not_met(
    app, client, canivote, wiki_conv, participant, failed, shown,
):
    canivote.default = 'not_eligible'
    canivote.policy_rules = NLWIKI_RAW
    canivote.criteria = [_criterion(rule['metric'], index not in failed)
                         for index, rule in enumerate(NLWIKI_RAW)]
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=DAY1):
        response = client.get(ENTRY)

    data = response.get_json()['data']
    assert data['eligibility'] == {
        'outcome': 'not_eligible', 'rules': shown,
        # A refusal is asked again after an hour, not before.
        'retryAt': '2026-12-03T11:00:00Z', 'checksAgain': True,
    }
    # Never canivote's observed values or its prose.
    body = response.get_data(as_text=True)
    assert '21 edits observed' not in body and 'required prose' not in body
    assert canivote.calls == [participant.mw_username]


def test_a_policy_changed_since_the_check_names_no_rule(
    app, client, canivote, wiki_conv, participant,
):
    """Position 0 was an edit count at the check; the list now has another rule there."""
    canivote.default = 'not_eligible'
    login(client, participant.mw_username)
    client.get(ENTRY)
    canivote.policy_rules = [FIRST_EDIT_RULE, EDITS_RULE]
    from services.eligibility_policies import POLICY_CACHE
    POLICY_CACHE.clear()

    data = client.get(ENTRY).get_json()['data']

    assert data['eligibility']['outcome'] == 'not_eligible'
    assert data['eligibility']['rules'] is None


def test_no_such_account_has_its_own_outcome(app, client, canivote, wiki_conv, participant):
    canivote.default = 'no_such_account'
    login(client, participant.mw_username)

    data = client.get(ENTRY).get_json()['data']

    assert (data['reason'], data['eligibility']['outcome'], data['eligibility']['rules']) == (
        'access-wiki-ineligible', 'no_account', None)
    # Nothing to pair: the policy list is not read.
    assert canivote.policy_fetches == []


def test_indeterminate_names_the_rule_that_could_not_be_measured(
    app, client, canivote, wiki_conv, participant,
):
    canivote.default = 'indeterminate'
    canivote.policy_rules = NLWIKI_RAW
    canivote.criteria = [_criterion(rule['metric'], None if index == 3 else True)
                         for index, rule in enumerate(NLWIKI_RAW)]
    login(client, participant.mw_username)

    data = client.get(ENTRY).get_json()['data']

    assert (data['certainty'], data['eligibility']['outcome']) == ('inconclusive', 'indeterminate')
    assert data['eligibility']['rules'] == [FIRST_EDIT_RULE]


def test_could_not_check_says_when_and_try_again_makes_no_early_call(
    app, client, canivote, wiki_conv, participant,
):
    """The Try again control loads the entry page again: inside the wait it answers from
    what is stored, and canivote is asked again only once the wait is over."""
    canivote.default = 'failure'
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=DAY1):
        first = client.get(ENTRY).get_json()['data']
    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        again = client.get(ENTRY).get_json()['data']

    assert first['eligibility'] == {'outcome': 'unavailable', 'rules': None,
                                    'retryAt': '2026-12-03T10:01:00Z', 'checksAgain': True}
    assert again['eligibility'] == first['eligibility']
    assert canivote.calls == [participant.mw_username]
    assert canivote.policy_fetches == []

    canivote.default = 'eligible'
    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=61)):
        later = client.get(ENTRY).get_json()['data']
    assert later['state'] == 'join'
    assert canivote.calls == [participant.mw_username] * 2


def test_without_a_checker_the_entry_page_offers_no_try_again(
    app, client, canivote, wiki_conv, participant,
):
    """No canivote address: no visit can ask, so the refusal says no check runs (S10) and
    carries no eligibility detail: no time, no Try again."""
    app.config['ACCOUNT_ELIGIBILITY_URL'] = ''
    login(client, participant.mw_username)

    data = client.get(ENTRY).get_json()['data']

    assert (data['state'], data['reason'], data['certainty']) == (
        'invite_denied', 'access-check-not-running', 'temporary')
    assert 'eligibility' not in data
    assert canivote.calls == []


def test_a_closed_consultation_s_entry_page_offers_no_try_again(
    app, client, canivote, wiki_conv, participant,
):
    """R11: once closed, nobody is sent to canivote again: the rules not met still show,
    but no time and no Try again."""
    canivote.default = 'not_eligible'
    login(client, participant.mw_username)
    with patch(CLOCK, return_value=DAY1):
        assert client.get(ENTRY).get_json()['data']['eligibility'] is not None
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        data = client.get(ENTRY).get_json()['data']

    assert data['state'] == 'invite_denied'
    assert data['eligibility'] == {'outcome': 'not_eligible', 'rules': [EDITS_RULE],
                                   'retryAt': None, 'checksAgain': False}
    assert canivote.calls == [participant.mw_username]


@pytest.mark.parametrize(('verdict', 'reason', 'outcome'), (
    ('not_eligible', 'access-wiki-ineligible', 'not_eligible'),
    ('indeterminate', 'access-could-not-confirm', 'indeterminate'),
))
def test_once_participation_ended_a_never_joined_account_s_stored_refusal_offers_no_try_again(
    app, client, canivote, wiki_conv, participant, verdict, reason, outcome,
):
    """S10: past the last participation phase, not closed, never joined: nobody is sent to
    canivote for this account again, so the stored refusal keeps its rules but names no
    time and offers no Try again."""
    canivote.default = verdict
    login(client, participant.mw_username)
    with patch(CLOCK, return_value=DAY1):
        before = client.get(ENTRY).get_json()['data']
    assert before['eligibility']['checksAgain'] is True
    assert before['eligibility']['retryAt'] is not None
    wiki_conv.phase_public_results = True
    db.session.commit()
    assert wiki_conv.closed_at is None

    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        data = client.get(ENTRY).get_json()['data']

    assert (data['state'], data['reason']) == ('invite_denied', reason)
    assert data['eligibility'] == {'outcome': outcome, 'rules': [EDITS_RULE],
                                   'retryAt': None, 'checksAgain': False}
    assert canivote.calls == [participant.mw_username]


def test_once_participation_ended_someone_who_joined_still_gets_the_time_of_the_next_check(
    app, client, canivote, wiki_conv, participant,
):
    """The other side of the same condition: a joined person is still re-checked after
    participation ended (until close), so their refusal keeps its time."""
    _join(participant, wiki_conv)
    canivote.default = 'not_eligible'
    wiki_conv.phase_public_results = True
    db.session.commit()
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=DAY1):
        data = client.get(ENTRY).get_json()['data']

    assert data['state'] == 'access_lost'
    assert data['eligibility']['checksAgain'] is True
    assert data['eligibility']['retryAt'] is not None


def test_a_closed_consultation_s_entry_page_says_no_check_runs_after_a_failed_one(
    app, client, canivote, wiki_conv, participant,
):
    """S10: a check that failed before close left no verdict; after close no check runs,
    so the entry page does not say "did not answer just now" and offers no Try again."""
    canivote.default = 'failure'
    login(client, participant.mw_username)
    with patch(CLOCK, return_value=DAY1):
        before = client.get(ENTRY).get_json()['data']
    assert before['reason'] == 'access-could-not-confirm'
    assert before['eligibility']['checksAgain'] is True
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        data = client.get(ENTRY).get_json()['data']

    assert (data['state'], data['reason'], data['certainty']) == (
        'invite_denied', 'access-check-not-running', 'temporary')
    assert 'eligibility' not in data
    assert canivote.calls == [participant.mw_username]


# ── S2, S10: one reason when no check can run for this account ────────────────

@pytest.mark.parametrize('page', ('workspace', 'about', 'participation-entry'))
def test_a_closed_consultation_tells_a_never_joined_account_no_check_runs(
    app, client, canivote, wiki_conv, participant, page,
):
    """S2: not "not checked yet" with a way to the entry page: nothing runs there either."""
    wiki_conv.phase_public_results = True
    _close(wiki_conv)
    login(client, participant.mw_username)

    for live_check in (False, True):
        decision = _check(wiki_conv, participant, live_check=live_check)
        assert (decision.allowed, decision.viewer, decision.reason, decision.certainty) == (
            False, 'refused', 'access-check-not-running', 'temporary')
    response = client.get(f'/api/v1/conversations/wiki-conv/{page}')
    if page == 'participation-entry':
        data = response.get_json()['data']
        assert (data['state'], data['reason']) == ('invite_denied', 'access-check-not-running')
        assert 'eligibility' not in data
    elif response.status_code == 403:
        assert response.get_json()['error']['details']['reason'] == 'access-check-not-running'
    else:
        # After close About is open to everyone; it then carries no refusal to word.
        assert (page, response.status_code) == ('about', 200)
    assert canivote.calls == []


@pytest.mark.parametrize('live_check', (False, True))
def test_once_participation_ended_a_never_joined_account_with_no_verdict_is_told_no_check_runs(
    app, canivote, wiki_conv, participant, live_check,
):
    decision = _check(wiki_conv, participant, live_check=live_check,
                      participation_ended=True)

    assert (decision.allowed, decision.viewer, decision.reason, decision.certainty) == (
        False, 'refused', 'access-check-not-running', 'temporary')
    assert canivote.calls == []


def test_once_participation_ended_the_entry_page_offers_a_never_joined_account_no_try_again(
    app, client, canivote, wiki_conv, participant,
):
    """pr-check-combined item 1: participation has ended, the consultation is not closed,
    and the account passed the entry check the same day but never joined."""
    login(client, participant.mw_username)
    with patch(CLOCK, return_value=DAY1):
        assert client.get(ENTRY).get_json()['data']['state'] == 'join'
    wiki_conv.phase_public_results = True
    db.session.commit()
    assert wiki_conv.closed_at is None

    with patch(CLOCK, return_value=SAME_DAY):
        data = client.get(ENTRY).get_json()['data']
        workspace = client.get('/api/v1/conversations/wiki-conv/workspace')

    assert (data['state'], data['reason'], data['certainty']) == (
        'invite_denied', 'access-check-not-running', 'temporary')
    assert 'eligibility' not in data
    assert workspace.status_code == 403
    assert workspace.get_json()['error']['details']['reason'] == 'access-check-not-running'
    assert canivote.calls == [participant.mw_username]


@pytest.mark.parametrize('live_check', (False, True))
def test_without_a_checker_an_account_with_no_verdict_is_told_no_check_runs(
    app, canivote, wiki_conv, participant, live_check,
):
    app.config['ACCOUNT_ELIGIBILITY_URL'] = ''

    decision = _check(wiki_conv, participant, live_check=live_check)

    assert (decision.allowed, decision.reason, decision.certainty) == (
        False, 'access-check-not-running', 'temporary')
    assert canivote.calls == []


def test_an_open_consultation_with_a_checker_still_says_not_checked_yet_on_a_plain_read(
    app, canivote, wiki_conv, participant,
):
    decision = _check(wiki_conv, participant)

    assert (decision.allowed, decision.reason, decision.certainty) == (
        False, 'access-not-checked-yet', 'temporary')
    assert canivote.calls == []


def test_a_stored_indeterminate_verdict_keeps_its_own_answer_when_no_check_runs(
    app, canivote, wiki_conv, participant,
):
    """"Could not measure a rule" is about the account, not about the check running."""
    canivote.default = 'indeterminate'
    with patch(CLOCK, return_value=DAY1):
        _check(wiki_conv, participant, live_check=True)
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY1 + timedelta(seconds=30)):
        decision = _check(wiki_conv, participant, live_check=True)

    assert (decision.reason, decision.certainty) == ('access-could-not-confirm', 'inconclusive')


def test_an_invite_only_refusal_has_no_eligibility_detail(app, client, participant):
    conv = Conversation(slug='invite-conv', polis_id='inv123456', title='Invite', active=True,
                        access_policy='invite_only', gated=True, gating_type='invite_only')
    db.session.add(conv)
    db.session.commit()
    login(client, participant.mw_username)

    data = client.get('/api/v1/conversations/invite-conv/participation-entry').get_json()['data']

    assert data['state'] == 'invite_denied'
    assert 'eligibility' not in data


# ── R13: a kept verdict counts for at most 7 days without a successful check ──

def test_a_joined_person_past_seven_days_without_a_successful_check_is_not_confirmed(
    app, canivote, wiki_conv, participant,
):
    """R13 (owner, 2026-12-09): after KEPT_VERDICT_CAP without a successful re-check, a
    joined person is answered as with no verdict at all: could not confirm, temporary."""
    _join(participant, wiki_conv)
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant).allowed is True

    canivote.default = 'failure'
    with patch(CLOCK, return_value=DAY1 + timedelta(days=6, hours=23)):
        assert _check(wiki_conv, participant).allowed is True
    with patch(CLOCK, return_value=DAY1 + timedelta(days=7, seconds=1)):
        decision = _check(wiki_conv, participant)

    assert decision.allowed is False
    assert (decision.viewer, decision.reason, decision.certainty) == (
        'refused', 'access-could-not-confirm', 'temporary')


def test_after_close_the_seven_day_cap_does_not_apply(app, canivote, wiki_conv, participant):
    """R13 caps a kept verdict only while the consultation is open; after close nothing is
    re-checked (R11), so the last verdict keeps answering past seven days, with no call."""
    _join(participant, wiki_conv)
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant).allowed is True
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY1 + timedelta(days=8)):
        decision = _check(wiki_conv, participant)

    assert (decision.allowed, decision.answer.state) == (True, 'authorised')
    assert canivote.calls == [participant.mw_username]


def test_a_wiki_based_save_with_no_policy_is_refused(admin_client, conversation, canivote_policies):
    """Owner, 2026-12-09 (Q126): wiki-based access with no policy would admit nobody, so the
    save is refused with the unlisted-policy code, and nothing is stored."""
    response = admin_client.put(
        f'/api/v1/admin/conversations/{conversation.id}/settings',
        json=_settings_body(conversation, gated=True, gatingType='wiki_based',
                            eligibilityEventId='', eligibilityLabel=''),
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    error = response.get_json()['error']
    assert error['details']['codes'] == {'eligibilityEventId': 'eligibility_policy_unlisted'}
    db.session.refresh(conversation)
    assert (conversation.gated, conversation.gating_type) != (True, 'wiki_based')


# ── S3 + staff: after close, the consultation's own moderators and organizers ──

def _close(conv):
    conv.closed_at, conv.active, conv.paused = DAY1.replace(tzinfo=None), False, False
    db.session.commit()


@pytest.mark.parametrize('role', ('moderator', 'organizer'))
def test_after_close_the_consultations_staff_are_admitted_without_joining(
    app, canivote, wiki_conv, participant, role,
):
    """Owner, 2026-12-09 (S3 plus staff): after close the consultation's own moderators
    and organizers get in like the people who joined, with no verdict and no call."""
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=wiki_conv.id,
                             role=role))
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY2):
        assert _check(wiki_conv, participant).allowed is True
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    assert canivote.calls == []


def test_after_close_a_site_admin_without_a_role_is_not_admitted(
    app, canivote, wiki_conv, admin_participant,
):
    """A site admin is not the consultation's staff as such (owner Q110)."""
    other = Conversation(slug='other-conv', polis_id='other123456', title='Other')
    db.session.add(other)
    db.session.flush()
    db.session.add(AdminRole(participant_id=admin_participant.id, conversation_id=other.id,
                             role='organizer'))
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY2):
        decision = _check(wiki_conv, admin_participant)
    assert decision.allowed is False
    assert canivote.calls == []


def test_after_close_an_account_that_never_joined_is_still_not_admitted(
    app, canivote, wiki_conv, participant,
):
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    _close(wiki_conv)

    with patch(CLOCK, return_value=DAY2):
        assert _check(wiki_conv, participant).allowed is False


# ── Q131: after close, a same-day passing verdict admits only people who joined ──

SAME_DAY = DAY1 + timedelta(hours=3)


@pytest.mark.parametrize('live_check', (False, True))
def test_after_close_a_same_day_passing_verdict_does_not_admit_someone_who_never_joined(
    app, canivote, wiki_conv, participant, live_check,
):
    """Owner Q131: someone who passed the entry check earlier the same UTC day but never
    joined is refused once the consultation has closed, whatever their stored verdict."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    calls = len(canivote.calls)
    _close(wiki_conv)

    with patch(CLOCK, return_value=SAME_DAY):
        decision = _check(wiki_conv, participant, live_check=live_check)
    assert decision.allowed is False
    assert decision.viewer == 'refused'
    assert decision.reason == 'access-check-not-running'
    assert len(canivote.calls) == calls


@pytest.mark.parametrize('when', (SAME_DAY, DAY1 + timedelta(days=10)))
def test_after_close_someone_who_joined_keeps_their_last_verdict(
    app, canivote, wiki_conv, participant, when,
):
    """Q131 leaves R11 as it was: a person who joined is answered from their last verdict,
    the same day and with no 7-day cap after close."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    _join(participant, wiki_conv)
    calls = len(canivote.calls)
    _close(wiki_conv)

    with patch(CLOCK, return_value=when):
        assert _check(wiki_conv, participant).allowed is True
    assert len(canivote.calls) == calls


@pytest.mark.parametrize('role', ('moderator', 'organizer'))
def test_after_close_staff_with_a_same_day_verdict_stay_admitted(
    app, canivote, wiki_conv, participant, role,
):
    """Q131 does not touch the consultation's own staff after close (S3 staff)."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=wiki_conv.id,
                             role=role))
    _close(wiki_conv)

    with patch(CLOCK, return_value=SAME_DAY):
        assert _check(wiki_conv, participant).allowed is True
        assert _check(wiki_conv, participant, live_check=True).allowed is True


# ── Q135: past the last participation phase an invitation admits only who joined ──

def _invite(participant, conv):
    db.session.add(ConversationInvite(conversation_id=conv.id,
                                      mw_username=participant.mw_username,
                                      mw_user_id=participant.mw_user_id))
    db.session.commit()


# (route, flag of the current stage, or None for closed)
Q135_BEFORE = [
    pytest.param('default_7', 'phase_informed_voting', id='default_7-informed-vote'),
    pytest.param('no_informed_vote', 'phase_argument_mapping', id='no_informed_vote-arguments'),
]
Q135_AFTER = [
    pytest.param('default_7', 'phase_public_results', id='default_7-report'),
    pytest.param('no_informed_vote', 'phase_cleanup', id='no_informed_vote-cleanup'),
    pytest.param('default_7', None, id='closed'),
]


Q135_INTRO = '<p>What this consultation is about.</p>'


def _q135_admitted(client):
    """About admits the viewer: before close a refusal is a 403; after close About is open
    to everyone, and only an admitted viewer gets the description."""
    response = client.get('/api/v1/conversations/wiki-conv/about')
    if response.status_code == 403:
        return False
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']['descriptionHtml'] == Q135_INTRO


def _at_stage(conv, route, flag):
    conv.intro_text = 'What this consultation is about.'
    conv.phase_route = route
    if flag is None:
        conv.phase_public_results = True
        _close(conv)
    else:
        setattr(conv, flag, True)
        db.session.commit()


@pytest.mark.parametrize(('route', 'flag'), Q135_BEFORE)
def test_q135_an_invitee_who_never_joined_gets_in_before_the_end(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    canivote.default = 'not_eligible'
    _invite(participant, wiki_conv)
    _at_stage(wiki_conv, route, flag)
    login(client, participant.mw_username)

    assert _q135_admitted(client) is True
    assert canivote.calls == []


@pytest.mark.parametrize(('route', 'flag'), Q135_AFTER)
def test_q135_an_invitee_who_never_joined_is_refused_after_the_end(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    """Owner Q135: the invitation no longer counts for someone who never joined; they are
    answered like anyone else, and canivote's refusal stands."""
    canivote.default = 'not_eligible'
    _invite(participant, wiki_conv)
    _at_stage(wiki_conv, route, flag)
    login(client, participant.mw_username)

    assert _q135_admitted(client) is False


@pytest.mark.parametrize(('route', 'flag'), Q135_AFTER)
def test_q135_an_invitee_who_joined_stays_in_after_the_end(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    canivote.default = 'not_eligible'
    _invite(participant, wiki_conv)
    _join(participant, wiki_conv)
    _at_stage(wiki_conv, route, flag)
    login(client, participant.mw_username)

    assert _q135_admitted(client) is True
    assert canivote.calls == []


@pytest.mark.parametrize('role', ('moderator', 'organizer'))
def test_q135_invited_staff_who_never_joined_stay_in_after_close(
    app, client, canivote, wiki_conv, participant, role,
):
    canivote.default = 'not_eligible'
    _invite(participant, wiki_conv)
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=wiki_conv.id,
                             role=role))
    _at_stage(wiki_conv, 'default_7', None)

    assert _check(wiki_conv, participant).allowed is True
    assert canivote.calls == []


# ── Q141: from the end of the last participation phase, only who joined plus the staff ──

# (route, flag of the current stage): past the last participation phase, not yet closed.
Q141_ENDED = [
    pytest.param('default_7', 'phase_public_results', id='default_7-report'),
    pytest.param('no_informed_vote', 'phase_cleanup', id='no_informed_vote-cleanup'),
]


def _ended(conv):
    """The moment the app passes to check_access (Q135, Q141)."""
    from app import _joining_open
    return not _joining_open(conv)


@pytest.mark.parametrize(('route', 'flag'), Q141_ENDED)
def test_q141_a_fresh_passing_verdict_does_not_admit_someone_who_never_joined_once_ended(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    """Owner Q141: once the last participation phase has ended, even before close, someone
    who never joined is refused whatever their same-day passing verdict, and is not sent
    to canivote again."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    calls = len(canivote.calls)
    _at_stage(wiki_conv, route, flag)
    assert wiki_conv.closed_at is None
    assert _ended(wiki_conv) is True
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=SAME_DAY):
        assert _q135_admitted(client) is False
        for live_check in (False, True):
            decision = _check(wiki_conv, participant, live_check=live_check,
                              participation_ended=True)
            assert decision.allowed is False
            assert decision.viewer == 'refused'
            assert decision.reason == 'access-check-not-running'
    assert len(canivote.calls) == calls


@pytest.mark.parametrize(('route', 'flag'), Q141_ENDED)
def test_q141_the_entry_check_does_not_ask_for_someone_who_never_joined_once_ended(
    app, canivote, wiki_conv, participant, route, flag,
):
    """Owner Q141: a live check on the entry page the next day (no fresh verdict) would
    otherwise ask canivote and admit on a passing answer; nobody new can get in now."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    calls = len(canivote.calls)
    _at_stage(wiki_conv, route, flag)

    with patch(CLOCK, return_value=DAY2):
        decision = _check(wiki_conv, participant, live_check=True,
                          participation_ended=_ended(wiki_conv))
    assert decision.allowed is False
    assert decision.reason == 'access-check-not-running'
    assert len(canivote.calls) == calls


@pytest.mark.parametrize(('route', 'flag'), Q141_ENDED)
def test_q141_someone_who_joined_stays_in_once_ended(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    _join(participant, wiki_conv)
    _at_stage(wiki_conv, route, flag)
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=SAME_DAY):
        assert _q135_admitted(client) is True


@pytest.mark.parametrize(('route', 'flag'), Q141_ENDED)
@pytest.mark.parametrize('role', ('moderator', 'organizer'))
def test_q141_own_staff_without_a_verdict_are_admitted_once_ended(
    app, canivote, wiki_conv, participant, route, flag, role,
):
    """Owner Q141: the S3 staff admission starts at the same moment, not only at close."""
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=wiki_conv.id,
                             role=role))
    _at_stage(wiki_conv, route, flag)

    with patch(CLOCK, return_value=DAY2):
        ended = _ended(wiki_conv)
        assert _check(wiki_conv, participant, participation_ended=ended).allowed is True
        assert _check(wiki_conv, participant, live_check=True,
                      participation_ended=ended).allowed is True
    assert canivote.calls == []


@pytest.mark.parametrize(('route', 'flag'), Q135_BEFORE)
def test_q141_before_the_end_a_fresh_passing_verdict_still_admits(
    app, client, canivote, wiki_conv, participant, route, flag,
):
    """Before the last participation phase has ended nothing changes."""
    with patch(CLOCK, return_value=DAY1):
        assert _check(wiki_conv, participant, live_check=True).allowed is True
    calls = len(canivote.calls)
    _at_stage(wiki_conv, route, flag)
    assert _ended(wiki_conv) is False
    login(client, participant.mw_username)

    with patch(CLOCK, return_value=SAME_DAY):
        assert _q135_admitted(client) is True
    assert len(canivote.calls) == calls
