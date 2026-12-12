"""Participant list labels on a wiki-based consultation (#406 part e; owner 2026-12-09).

Each joined person gets Invited / Eligible / No longer eligible from the invitation list
and the stored checks, with the policy's rules not met and the day of the check. Labels go
to organizers and site admins only: a moderator's payload has none, so a pseudonym is never
tied to an eligibility fact. The list never asks canivote about anyone, and never shows
what a check observed.

Synthetic accounts only. canivote is faked through ``services.eligibility.requests.get``
(the ``/check`` call) and ``eligibility_policies.fetch_policies`` (the policy list); both
record what they were asked. ``_warm`` puts the policy list in the cache, as a visit to
Settings or the entry page would; ``no_network`` records every outbound request.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests

from db import (AdminRole, Conversation, ConversationInvite, EligibilityVerdict,
                Participant, Participation, db)
from services import admin_participants
from services.access import check_access
from services.admin_participants import build_admin_participant_roster
from services.eligibility import check_eligibility
from tests.conftest import _xid, login

POLICY = 'nlwiki-stemprocedure'
BASE = 'https://canivote.example'
BLOCKED_RULE = {'metric': 'is_blocked', 'wiki': 'nl.wikipedia.org', 'operator': 'is',
                'value': False}
EDITS_RULE = {'metric': 'edit_count', 'wiki': 'nl.wikipedia.org', 'operator': 'more_than',
              'value': 100}
RAW_RULES = [BLOCKED_RULE, EDITS_RULE]
EDITS_REF = {'index': 1, 'metric': 'edit_count'}
# What canivote would say it observed; none of it may ever reach the roster.
OBSERVED_COUNT = 734211
OBSERVED_DISPLAY = 'seven-three-four edits, last on 2026-11-30'


class FakeCanivote:
    """Records every ``/check`` call; unreachable unless ``payload`` is set."""

    def __init__(self):
        self.calls = []
        self.payload = None
        self.policy_fetches = []
        self.policies_available = True

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        if self.payload is None:
            raise ConnectionError('canivote is unreachable')
        response = MagicMock()
        response.status_code = 200
        response.headers = {}
        response.json.return_value = self.payload
        return response


@pytest.fixture
def canivote(app, monkeypatch):
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    fake = FakeCanivote()

    def fetch(base_url, *, user_agent, get=None):
        fake.policy_fetches.append(base_url)
        if not fake.policies_available:
            raise ValueError('no policy list')
        return [{'id': POLICY, 'title': 'Stemprocedure', 'wiki': 'nl.wikipedia.org',
                 'rules': list(RAW_RULES), 'raw_rules': list(RAW_RULES), 'sources': []}]

    from services import eligibility_policies
    monkeypatch.setattr(eligibility_policies, 'fetch_policies', fetch)
    with patch('services.eligibility.requests.get', side_effect=fake):
        yield fake


def _warm(canivote):
    """Put the policy list in the cache, as another page's read would have."""
    from services.eligibility_policies import POLICY_CACHE
    assert POLICY_CACHE.get(BASE, user_agent='test') is not None
    assert canivote.policy_fetches == [BASE]


@pytest.fixture
def no_network(app):
    """canivote configured, nothing cached, and every outbound HTTP request of this
    process recorded and refused (``requests.get``, sessions, the real policy fetch)."""
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    requested = []

    def refuse(session, method, url, **kwargs):
        requested.append((method, url))
        raise requests.ConnectionError('no request may leave from this page')

    with patch('requests.sessions.Session.request', autospec=True, side_effect=refuse):
        yield requested


def _conv(**overrides):
    values = dict(slug='wiki-conv', polis_id='wiki123456', title='Wiki', active=True,
                  access_policy='invite_only', gated=True, gating_type='wiki_based',
                  eligibility_event_id=POLICY)
    values.update(overrides)
    conv = Conversation(**values)
    db.session.add(conv)
    db.session.commit()
    return conv


@pytest.fixture
def wiki_conv(app):
    return _conv()


def _person(user_id, username, conv, pseudonym, *, invited=False):
    person = Participant(mw_user_id=user_id, mw_username=username, xid=_xid(user_id))
    db.session.add(person)
    db.session.flush()
    db.session.add(Participation(conversation_id=conv.id, participant_id=person.id,
                                 pseudonym=pseudonym))
    if invited:
        db.session.add(ConversationInvite(conversation_id=conv.id, mw_username=username,
                                          mw_user_id=user_id))
    db.session.commit()
    return person


def _days_ago(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def _store(person, verdict, *, checked=None, failed=(), unmeasured=(), retry_failed=False):
    """A stored check, as ``check_eligibility`` leaves it. ``verdict`` None: only an
    attempt that canivote never answered. A successful check writes the attempt and the
    check as one moment; ``retry_failed`` adds a later call that got no answer."""
    checked_at = None if verdict is None else (checked or _days_ago(0))
    attempted_at = checked_at
    if verdict is None or retry_failed:
        attempted_at = datetime.now(timezone.utc) + timedelta(seconds=1)
    db.session.add(EligibilityVerdict(
        participant_id=person.id, policy_id=POLICY, verdict=verdict,
        failed_rules=list(failed), unmeasured_rules=list(unmeasured),
        checked_at=checked_at, attempted_at=attempted_at,
    ))
    db.session.commit()


def _viewer(client, conv, role):
    viewer = Participant(mw_user_id=71000, mw_username='Viewer account', xid=_xid(71000))
    db.session.add(viewer)
    db.session.flush()
    db.session.add(AdminRole(participant_id=viewer.id, conversation_id=conv.id, role=role))
    db.session.commit()
    login(client, 'Viewer account')


def _rows(client, conv):
    response = client.get(f'/api/v1/admin/conversations/{conv.id}/participants')
    assert response.status_code == 200
    return response.get_json()['data']['participants']


def _row(client, conv, person):
    return next(row for row in _rows(client, conv) if row['participantId'] == person.id)


# ── The table (owner, 2026-12-09, B5-11) ──────────────────────────────────────

# stored check -> how to store it; None: nothing stored at all.
STORED = {
    'none': None,
    'attempt-only': dict(verdict=None),
    'eligible-today': dict(verdict='eligible'),
    # canivote unreachable since: the last good check still counts, up to 7 days (R13).
    'eligible-6-days-retry-failed': dict(verdict='eligible', checked=6, retry_failed=True),
    'eligible-8-days-retry-failed': dict(verdict='eligible', checked=8, retry_failed=True),
    # Passed, joined, and has not been back: nobody asked canivote again since.
    'eligible-8-days-absent': dict(verdict='eligible', checked=8),
    'not-eligible': dict(verdict='not_eligible', failed=[EDITS_REF]),
    'no-such-account': dict(verdict='not_eligible'),
    'could-not-measure': dict(verdict='indeterminate', unmeasured=[EDITS_REF]),
}

# (invited, stored check) -> (labels, rules named, a check date is told)
TABLE = [
    (True, 'eligible-today', ['invited', 'eligible'], None, True),
    (True, 'eligible-6-days-retry-failed', ['invited', 'eligible'], None, True),
    (True, 'eligible-8-days-retry-failed', ['invited'], None, False),
    (True, 'eligible-8-days-absent', ['invited', 'eligible'], None, True),
    (True, 'not-eligible', ['invited'], None, False),
    (True, 'could-not-measure', ['invited'], None, False),
    (True, 'none', ['invited'], None, False),
    (True, 'attempt-only', ['invited'], None, False),
    (False, 'eligible-today', ['eligible'], None, True),
    (False, 'eligible-6-days-retry-failed', ['eligible'], None, True),
    (False, 'eligible-8-days-retry-failed', ['no_longer_eligible'], None, True),
    (False, 'eligible-8-days-absent', ['eligible'], None, True),
    (False, 'not-eligible', ['no_longer_eligible'], [EDITS_RULE], True),
    (False, 'no-such-account', ['no_longer_eligible'], None, True),
    (False, 'could-not-measure', [], None, False),
    (False, 'none', [], None, False),
    (False, 'attempt-only', [], None, False),
]


def _stored(person, name):
    spec = STORED[name]
    if spec is None:
        return
    spec = dict(spec)
    if 'checked' in spec:
        spec['checked'] = _days_ago(spec['checked'])
    _store(person, spec.pop('verdict'), **spec)


@pytest.mark.parametrize(
    'invited, stored, labels, rules, dated', TABLE,
    ids=[f'{"invited" if row[0] else "not-invited"}+{row[1]}' for row in TABLE],
)
def test_each_combination_gets_its_labels(
    admin_client, canivote, wiki_conv, invited, stored, labels, rules, dated,
):
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter', invited=invited)
    _stored(person, stored)
    _warm(canivote)

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']

    assert eligibility['labels'] == labels
    assert eligibility['rulesNotMet'] == rules
    assert (eligibility['checkedOn'] is not None) is dated
    assert canivote.calls == []
    assert canivote.policy_fetches == [BASE]  # the warm-up, nothing since


def test_after_close_the_last_check_counts_for_good(admin_client, canivote, app):
    """R11: a closed consultation answers from the last verdict, with no 7-day cap."""
    conv = _conv(active=False, closed_at=datetime.now(timezone.utc))
    person = _person(72001, 'Synthetic Person', conv, 'quiet-otter')
    _store(person, 'eligible', checked=_days_ago(40))

    assert _row(admin_client, conv, person)['eligibility']['labels'] == ['eligible']
    assert canivote.calls == []


ELIGIBLE_ANSWER = {'verdict': 'eligible', 'policy': POLICY, 'criteria': [
    {'metric': 'edit_count', 'passed': True},
]}


@pytest.mark.parametrize('reachable', (False, True), ids=('unreachable', 'reachable'))
@pytest.mark.parametrize('stored', sorted(set(STORED) - {'attempt-only'}))
def test_eligible_follows_the_access_check(
    admin_client, canivote, wiki_conv, stored, reachable,
):
    """Not invited: wherever the list says "Eligible", the shared access check admits the
    person on their next request, with canivote unreachable and with canivote answering
    "eligible" again. The one stored state where that depends on canivote is the person
    who has not been back for over 7 days: the list keeps their check, and the access
    check re-checks them when they return."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _stored(person, stored)

    labels = _row(admin_client, wiki_conv, person)['eligibility']['labels']
    assert canivote.calls == []

    if reachable:
        canivote.payload = ELIGIBLE_ANSWER
    participation = Participation.query.filter_by(participant_id=person.id).one()
    admitted = check_access(wiki_conv, person, participation=participation).allowed
    if 'eligible' in labels:
        assert admitted or (stored == 'eligible-8-days-absent' and not reachable)
    elif not reachable:
        assert not admitted


def test_someone_who_has_not_been_back_keeps_eligible(admin_client, canivote, wiki_conv):
    """Passed, joined, away for 8 days, canivote working: nothing re-checks an absent
    person, so nothing says they lost access. Their next visit re-checks and admits."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _stored(person, 'eligible-8-days-absent')

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']
    assert eligibility['labels'] == ['eligible']
    assert canivote.calls == []

    canivote.payload = ELIGIBLE_ANSWER
    participation = Participation.query.filter_by(participant_id=person.id).one()
    assert check_access(wiki_conv, person, participation=participation).allowed


def test_a_failed_recheck_after_7_days_is_no_longer_eligible(
    admin_client, canivote, wiki_conv,
):
    """The same stored check, but the person came back while canivote was unreachable:
    the real access check tried, failed, and no longer admits them."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _stored(person, 'eligible-8-days-absent')
    participation = Participation.query.filter_by(participant_id=person.id).one()
    assert not check_access(wiki_conv, person, participation=participation).allowed
    asked = list(canivote.calls)
    assert len(asked) == 1

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']

    assert eligibility['labels'] == ['no_longer_eligible']
    assert canivote.calls == asked


def test_could_not_measure_is_not_access_lost(admin_client, canivote, wiki_conv):
    """A stored check that could not measure a rule: the access check answers "could not
    confirm", not "access lost", so the list has no label and tells nothing of the check."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _stored(person, 'could-not-measure')

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']
    assert eligibility == {'labels': [], 'rulesNotMet': None, 'checkedOn': None}

    participation = Participation.query.filter_by(participant_id=person.id).one()
    decision = check_access(wiki_conv, person, participation=participation)
    assert not decision.allowed
    assert decision.reason == 'access-could-not-confirm'
    assert decision.viewer != 'access_lost'


def test_not_eligible_is_access_lost(admin_client, canivote, wiki_conv):
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _stored(person, 'not-eligible')

    assert _row(admin_client, wiki_conv, person)['eligibility']['labels'] == [
        'no_longer_eligible']

    participation = Participation.query.filter_by(participant_id=person.id).one()
    assert check_access(wiki_conv, person, participation=participation).viewer == 'access_lost'


# ── Who sees them (B5-10) ─────────────────────────────────────────────────────

def _labelled_people(conv):
    invited = _person(72001, 'Aaron Example', conv, 'quiet-otter', invited=True)
    _store(invited, 'eligible')
    lost = _person(72002, 'Zelda Example', conv, 'amber-fox')
    _store(lost, 'not_eligible', failed=[EDITS_REF])
    return invited, lost


def test_a_moderator_gets_no_labels_at_all(client, canivote, wiki_conv):
    _labelled_people(wiki_conv)
    _viewer(client, wiki_conv, 'moderator')

    response = client.get(f'/api/v1/admin/conversations/{wiki_conv.id}/participants')

    assert response.status_code == 200
    data = response.get_json()['data']
    assert [row['pseudonym'] for row in data['participants']] == ['amber-fox', 'quiet-otter']
    organizer_only = {'eligibility', 'labels', 'rulesNotMet', 'checkedAt', 'checkedOn'}
    for row in data['participants']:
        assert not organizer_only & set(row)
        assert row['username'] is None
    # Nothing anywhere in the payload: no label word, no rule, no check date.
    text = response.get_data(as_text=True)
    for word in ('eligib', 'invited', 'rulesNotMet', 'checkedAt', 'checkedOn', 'edit_count',
                 'is_blocked'):
        assert word not in text
    assert canivote.calls == []
    assert canivote.policy_fetches == []


def test_for_a_moderator_the_stored_checks_are_not_read(client, canivote, wiki_conv):
    _labelled_people(wiki_conv)
    _viewer(client, wiki_conv, 'moderator')

    with patch.object(admin_participants, 'stored_verdicts', return_value={}) as read:
        _rows(client, wiki_conv)

    read.assert_not_called()


def test_a_roster_serialized_without_usernames_carries_no_labels(app, canivote, wiki_conv):
    """The serializer's own guard: even a roster built with labels drops them when it is
    written for a viewer who gets pseudonyms only."""
    _labelled_people(wiki_conv)
    roster = build_admin_participant_roster(
        conversation=wiki_conv, polis_client=None, polis_pg_configured=False,
        participant_subject=lambda participant: None, rules_at=lambda refs: [EDITS_RULE],
    )
    assert all(row.eligibility is not None for row in roster.rows)

    data = roster.to_api(self_link='/self', conversation_link='/conv', include_usernames=False)

    assert all('eligibility' not in row for row in data['participants'])
    assert 'eligib' not in json.dumps(data)


def test_an_organizer_gets_the_labels(client, canivote, wiki_conv):
    invited, lost = _labelled_people(wiki_conv)
    _viewer(client, wiki_conv, 'organizer')
    _warm(canivote)

    rows = {row['participantId']: row for row in _rows(client, wiki_conv)}

    assert rows[invited.id]['eligibility']['labels'] == ['invited', 'eligible']
    assert rows[lost.id]['eligibility']['labels'] == ['no_longer_eligible']
    assert rows[lost.id]['eligibility']['rulesNotMet'] == [EDITS_RULE]
    assert canivote.calls == []


def test_a_site_admin_gets_the_labels(admin_client, canivote, wiki_conv):
    invited, lost = _labelled_people(wiki_conv)

    rows = {row['participantId']: row for row in _rows(admin_client, wiki_conv)}

    assert rows[invited.id]['eligibility']['labels'] == ['invited', 'eligible']
    assert rows[lost.id]['eligibility']['labels'] == ['no_longer_eligible']
    assert canivote.calls == []


@pytest.mark.parametrize('gating', ('invite_only', 'voucher', None))
def test_other_consultations_have_no_labels(admin_client, canivote, app, gating):
    conv = _conv(gated=gating is not None, gating_type=gating,
                 access_policy='invite_only' if gating else 'public')
    person = _person(72001, 'Synthetic Person', conv, 'quiet-otter', invited=True)
    _store(person, 'eligible')

    assert 'eligibility' not in _row(admin_client, conv, person)
    assert canivote.calls == []


# ── What is told, and what never is ───────────────────────────────────────────

def test_no_observed_value_reaches_the_roster(admin_client, canivote, wiki_conv):
    """The check is stored through the real path from an answer full of observed values;
    the roster then names the rule not met and nothing canivote observed."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    canivote.payload = {'verdict': 'not_eligible', 'policy': POLICY, 'criteria': [
        {'metric': 'is_blocked', 'passed': True,
         'observed': {'value': False, 'display': 'not blocked'}},
        {'metric': 'edit_count', 'passed': False,
         'required': {'value': 100, 'display': '100 edits'},
         'observed': {'value': OBSERVED_COUNT, 'display': OBSERVED_DISPLAY},
         'explanation': OBSERVED_DISPLAY},
    ]}
    check_eligibility(person, POLICY, base_url=BASE, user_agent='test')
    asked = list(canivote.calls)
    assert len(asked) == 1
    _warm(canivote)

    response = admin_client.get(f'/api/v1/admin/conversations/{wiki_conv.id}/participants')

    eligibility = response.get_json()['data']['participants'][0]['eligibility']
    assert eligibility['labels'] == ['no_longer_eligible']
    assert eligibility['rulesNotMet'] == [EDITS_RULE]
    assert set(eligibility) == {'labels', 'rulesNotMet', 'checkedOn'}
    text = response.get_data(as_text=True)
    for observed in (str(OBSERVED_COUNT), OBSERVED_DISPLAY, 'observed', 'display',
                     'explanation', 'criteria'):
        assert observed not in text
    # Reading the list asked canivote nothing more.
    assert canivote.calls == asked


def test_the_check_is_told_as_a_day_without_a_time(admin_client, canivote, wiki_conv):
    """A check runs on the person's own page view: only its UTC day is sent, never the
    time of day, anywhere in the payload."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    moment = datetime(2026, 11, 30, 23, 47, 13, tzinfo=timezone.utc)
    db.session.add(EligibilityVerdict(
        participant_id=person.id, policy_id=POLICY, verdict='not_eligible',
        failed_rules=[EDITS_REF], unmeasured_rules=[], checked_at=moment, attempted_at=moment,
    ))
    db.session.commit()

    response = admin_client.get(f'/api/v1/admin/conversations/{wiki_conv.id}/participants')

    eligibility = response.get_json()['data']['participants'][0]['eligibility']
    assert eligibility['checkedOn'] == '2026-11-30'
    text = response.get_data(as_text=True)
    assert '23:47' not in text
    assert '2026-11-30T' not in text


def test_the_labels_add_no_username(admin_client, canivote, wiki_conv):
    _labelled_people(wiki_conv)

    for row in _rows(admin_client, wiki_conv):
        told = json.dumps(row['eligibility'])
        for username in ('Aaron Example', 'Zelda Example'):
            assert username not in told


def test_rules_that_cannot_be_paired_are_not_named(admin_client, canivote, wiki_conv):
    """The cached policy no longer has that rule at that position: the label and the day
    stay, no rule is named."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _store(person, 'not_eligible', failed=[{'index': 0, 'metric': 'edit_count'}])
    _warm(canivote)

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']

    assert eligibility['labels'] == ['no_longer_eligible']
    assert eligibility['rulesNotMet'] is None
    assert eligibility['checkedOn'] is not None
    assert canivote.calls == []


def test_the_policy_list_is_never_fetched_for_the_roster(admin_client, canivote, wiki_conv):
    """Nothing cached: the rule is not named rather than fetched; label and day stay."""
    person = _person(72001, 'Synthetic Person', wiki_conv, 'quiet-otter')
    _store(person, 'not_eligible', failed=[EDITS_REF])

    eligibility = _row(admin_client, wiki_conv, person)['eligibility']

    assert eligibility['labels'] == ['no_longer_eligible']
    assert eligibility['rulesNotMet'] is None
    assert eligibility['checkedOn'] is not None
    assert canivote.policy_fetches == []
    assert canivote.calls == []


def test_no_request_of_any_kind_leaves_from_the_roster(admin_client, no_network, wiki_conv):
    """Cold cache, canivote configured, every kind of stored check on the list: the roster
    starts no outbound request at all (not /check, not /policies, not anything else)."""
    people = []
    for index, stored in enumerate(sorted(STORED)):
        person = _person(72100 + index, f'Synthetic Person {index}', wiki_conv,
                         f'pseudonym-{index}', invited=index % 2 == 1)
        _stored(person, stored)
        people.append(person)

    rows = _rows(admin_client, wiki_conv)

    assert len(rows) == len(people)
    assert all(row['eligibility']['rulesNotMet'] is None for row in rows)
    assert any(row['eligibility']['labels'] == ['no_longer_eligible'] for row in rows)
    assert no_network == []


def test_the_recorder_sees_a_policy_fetch(app, no_network):
    """The guard above is not vacuous: the fetching read of the policy list is recorded."""
    from services.eligibility_policies import POLICY_CACHE
    assert POLICY_CACHE.get(BASE, user_agent='test') is None
    assert [url for _method, url in no_network] == [f'{BASE}/policies']


def test_openapi_documents_the_optional_eligibility(client):
    schemas = client.get('/api/v1/openapi.json').get_json()['components']['schemas']
    participant = schemas['AdminParticipant']

    assert 'eligibility' in participant['properties']
    assert 'eligibility' not in participant['required']
    eligibility = schemas['AdminParticipantEligibility']
    assert set(eligibility['properties']) == {'labels', 'rulesNotMet', 'checkedOn'}
    assert eligibility['additionalProperties'] is False
    assert set(eligibility['properties']['labels']['items']['enum']) == {
        'invited', 'eligible', 'no_longer_eligible',
    }
