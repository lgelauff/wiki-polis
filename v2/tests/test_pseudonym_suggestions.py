"""Pseudonym suggestions: always five, or a clear failure (#560).

Every name here is made up for the test; no real pseudonym is read.
"""

import itertools
import logging
from unittest.mock import patch

import pytest
from sqlalchemy import event

from db import Participant, Participation, db

ENTRY = '/api/v1/conversations/test-conv/participation-entry'
SUGGESTIONS = '/api/v1/conversations/test-conv/pseudonym-suggestions'

USED = [f'used-name{i}' for i in range(12)]
FREE = [f'free-name{i}' for i in range(8)]


@pytest.fixture
def used_names(app, conversation):
    """Other people's participations hold every name in USED."""
    for index, name in enumerate(USED):
        other = Participant(mw_user_id=5000 + index, mw_username=f'other{index}',
                            xid=f'xid-other-{index}')
        db.session.add(other)
        db.session.flush()
        db.session.add(Participation(participant_id=other.id,
                                     conversation_id=conversation.id, pseudonym=name))
    db.session.commit()
    return USED


def _draws(names):
    """A stand-in for coolname that hands out ``names`` in order, over and over."""
    source = itertools.cycle(names)
    return patch('app.coolname.generate_slug', side_effect=lambda _words: next(source))


class _PseudonymLookups:
    """Counts the queries that read used pseudonyms."""

    def __enter__(self):
        self.count = 0
        event.listen(db.engine, 'before_cursor_execute', self._seen)
        return self

    def __exit__(self, *exc):
        event.remove(db.engine, 'before_cursor_execute', self._seen)

    def _seen(self, conn, cursor, statement, parameters, context, executemany):
        if statement.lower().lstrip().startswith('select participations.pseudonym'):
            self.count += 1


def test_five_free_names_come_back_and_used_ones_are_left_out(
        auth_client, conversation, used_names):
    # Used and free names interleaved: the first batch holds more than five free ones.
    mixed = [name for pair in zip(USED, FREE) for name in pair]
    with _draws(mixed), _PseudonymLookups() as lookups:
        response = auth_client.get(SUGGESTIONS)

    assert response.status_code == 200
    suggestions = response.get_json()['data']['pseudonyms']
    assert len(suggestions) == 5
    assert len(set(suggestions)) == 5
    assert set(suggestions) <= set(FREE)
    # One query for the whole batch, not one per name tried.
    assert lookups.count == 1


def test_the_entry_payload_carries_five_suggestions(auth_client, conversation, used_names):
    with _draws(USED[:3] + FREE):
        response = auth_client.get(ENTRY)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['state'] == 'join'
    assert len(data['pseudonyms']) == 5
    assert set(data['pseudonyms']) <= set(FREE)


@pytest.mark.parametrize('path', [ENTRY, SUGGESTIONS])
def test_too_few_free_names_is_a_503_never_a_short_list(
        auth_client, conversation, used_names, path, caplog):
    # Three free names exist, five are asked for.
    with _draws(USED + FREE[:3]), caplog.at_level(logging.WARNING), \
            _PseudonymLookups() as lookups:
        response = auth_client.get(path)

    assert response.status_code == 503
    assert response.headers['Cache-Control'] == 'no-store'
    body = response.get_json()
    assert body['error']['code'] == 'pseudonyms_unavailable'
    assert 'data' not in body
    # The try limit is 200 names in batches of 20: ten lookups at most, not 200.
    assert 1 <= lookups.count <= 10
    # The log line has the counts and no name, used or free.
    line = next(record.getMessage() for record in caplog.records
                if 'pseudonym suggestions unavailable' in record.getMessage())
    assert '3 of 5 free after 200 tries' in line
    for name in USED + FREE:
        assert name not in caplog.text
        assert name not in response.get_data(as_text=True)


def test_someone_who_already_joined_is_sent_on_when_no_name_is_free(
        auth_client, participant, conversation, used_names):
    db.session.add(Participation(participant_id=participant.id,
                                 conversation_id=conversation.id, pseudonym='joined-otter'))
    db.session.commit()

    with _draws(USED) as draw:
        response = auth_client.get(ENTRY)

    assert response.status_code == 200
    assert response.get_json()['data']['state'] == 'redirect'
    # A page that shows no suggestions draws none.
    assert draw.call_count == 0


def test_a_refused_person_gets_the_refusal_when_no_name_is_free(
        auth_client, conversation, used_names):
    conversation.access_policy = 'invite_only'
    db.session.commit()

    with _draws(USED) as draw:
        response = auth_client.get(ENTRY)

    assert response.status_code == 200
    assert response.get_json()['data']['state'] == 'invite_denied'
    assert draw.call_count == 0
