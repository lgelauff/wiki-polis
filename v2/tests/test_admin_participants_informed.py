"""Informed opinion progress on the admin participants list (#690)."""

from datetime import datetime, timezone

import pytest

from db import Conversation, FeaturedStatement, Participant, Participation, db
from services.admin_participants import build_admin_participant_roster
from services.informed_voting import votable_statement_ids
from tests.conftest import _xid


class FakePolis:
    """Records every read, so "one read per consultation" is an assertion."""

    def __init__(self, *, explore=None, answered=None):
        self.explore = explore or {}
        self.answered = answered
        self.calls = []

    def get_hidden_statement_ids(self, zinvites):
        self.calls.append(('hidden', zinvites[0], tuple(zinvites)))
        return {zinvites[0]: {6}}

    def get_statement_progress_for_participants(self, zinvite, subjects):
        self.calls.append(('progress', zinvite, tuple(subjects)))
        return {s: self.explore.get(s, {'total': 10, 'voted': 0, 'remaining': 10})
                for s in subjects if s}

    def get_voted_statements_for_participants(self, zinvite, subjects):
        self.calls.append(('voted', zinvite, tuple(subjects)))
        if self.answered is None:
            return None
        return {s: set(self.answered.get(s, ())) for s in subjects if s}


@pytest.fixture
def informed_conv(app):
    conv = Conversation(
        slug='informed', polis_id='explore12345', title='Informed', active=True,
        access_policy='public', phase_informed_voting=True,
        phase6_polis_conversation_id='informed1234',
    )
    db.session.add(conv)
    db.session.commit()
    # Three cards a person can answer; one unconfirmed and one without text are not cards.
    db.session.add_all([
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=1, statement_text='A',
                          confirmed_by_admin=True, phase6_polis_statement_id=101),
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=2, statement_text='B',
                          confirmed_by_admin=True, phase6_polis_statement_id=102),
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=3, statement_text='C',
                          confirmed_by_admin=True, phase6_polis_statement_id=103),
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=4, statement_text='D',
                          confirmed_by_admin=False, phase6_polis_statement_id=104),
        FeaturedStatement(conversation_id=conv.id, polis_statement_id=5, statement_text=None,
                          confirmed_by_admin=True, phase6_polis_statement_id=105),
    ])
    for number, name in ((1, 'alpha'), (2, 'beta'), (3, 'gamma')):
        person = Participant(mw_user_id=number, mw_username=name, xid=_xid(number))
        db.session.add(person)
        db.session.flush()
        db.session.add(Participation(participant_id=person.id, conversation_id=conv.id,
                                     pseudonym=f'{name}-p'))
    db.session.commit()
    return conv


def _roster(conv, polis):
    return build_admin_participant_roster(
        conversation=conv, polis_client=polis, polis_pg_configured=True,
        participant_subject=lambda person: f'sub-{person.mw_username}',
    ).to_api(self_link='/self', conversation_link='/conv')


def test_informed_counts_match_the_cards_on_the_persons_screen(informed_conv):
    # 104 (unconfirmed) and 999 (not a featured statement) are answered but are no cards.
    polis = FakePolis(answered={'sub-alpha': {101, 102, 104, 999}, 'sub-beta': set()})

    db.session.add(FeaturedStatement(
        conversation_id=informed_conv.id, polis_statement_id=6, statement_text='Hidden',
        confirmed_by_admin=True, phase6_polis_statement_id=106,
    ))
    db.session.commit()
    data = _roster(informed_conv, polis)

    rows = {row['username']: row for row in data['participants']}
    assert data['informedStarted'] is True
    assert data['dataAvailability']['informedProgress'] is True
    assert votable_statement_ids(informed_conv.id, hidden_tids={6}) == {101, 102, 103}
    assert rows['alpha']['informedProgress'] == {'total': 3, 'voted': 2, 'remaining': 1}
    assert rows['beta']['informedProgress'] == {'total': 3, 'voted': 0, 'remaining': 3}
    # The Explore count stays, from the Explore conversation.
    assert rows['alpha']['statementProgress'] == {'total': 10, 'voted': 0, 'remaining': 10}
    # One read per metric for the whole list, never one per person.
    assert [(kind, zinvite) for kind, zinvite, _ in polis.calls] == [
        ('progress', 'explore12345'), ('hidden', 'explore12345'), ('voted', 'informed1234')]


def test_before_the_informed_phase_there_is_no_informed_count_and_no_read(informed_conv):
    informed_conv.phase_informed_voting = False
    db.session.commit()
    polis = FakePolis(answered={'sub-alpha': {101}})

    data = _roster(informed_conv, polis)

    assert data['informedStarted'] is False
    assert all(row['informedProgress'] is None for row in data['participants'])
    assert [kind for kind, _, _ in polis.calls] == ['progress']


def test_after_the_close_the_informed_counts_stay(informed_conv):
    informed_conv.phase_informed_voting = False
    informed_conv.phase_public_results = True
    informed_conv.active = False
    informed_conv.closed_at = datetime.now(timezone.utc)
    db.session.commit()

    data = _roster(informed_conv, FakePolis(answered={'sub-alpha': {103}}))

    rows = {row['username']: row for row in data['participants']}
    assert data['informedStarted'] is True
    assert rows['alpha']['informedProgress'] == {'total': 3, 'voted': 1, 'remaining': 2}


def test_an_unreadable_informed_round_says_so_and_guesses_nothing(informed_conv):
    data = _roster(informed_conv, FakePolis(answered=None))

    assert data['dataAvailability']['informedProgress'] is False
    assert all(row['informedProgress'] is None for row in data['participants'])
