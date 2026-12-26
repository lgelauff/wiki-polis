"""The cross-consultation view belongs to the caller alone (#483, #484)."""

import sqlite3
from datetime import datetime
from unittest.mock import patch

import pytest

from app import _conversation_subject
from db import (
    ACCOUNT_KIND_VOUCHER, Argument, ArgumentVote, AuditEvent, CommandReceipt,
    Conversation, FeaturedStatement, Participant, Participation, PublishedReport, db,
)
from polis_admin import PolisServerClient
from tests.conftest import _xid

URL = '/api/v1/contributions'


def _join(person, conv, pseudonym, *statements):
    joined = Participation(participant=person, conversation=conv, pseudonym=pseudonym,
                           new_stmt_ids=list(statements))
    db.session.add(joined)
    db.session.flush()
    return joined


def _receipt(part, key, *, kind='derivative', completed=True):
    receipt = CommandReceipt(
        participant_id=part.participant_id, conversation_id=part.conversation_id,
        command='statement.create', idempotency_key=key, request_hash='digest',
    )
    if completed:
        receipt.state = 'completed'
        receipt.completed_at = datetime(2026, 6, 1)
        receipt.response = {'kind': kind, 'statementId': 9}
    db.session.add(receipt)


def test_private_counts_are_scoped_by_participation_and_round(
    app, auth_client, participant, admin_participant, conversation,
):
    app.config['PARTICIAPI_SUB_SECRET'] = 'bound'
    conversation.phase_submission = True
    conversation.phase6_polis_conversation_id = 'second123'
    archived = Conversation(title='Earlier vote', slug='earlier', polis_id='earlier123',
                            active=False, closed_at=datetime(2026, 1, 1))
    demo = Conversation(title='Practice', slug='practice', polis_id='practice123',
                        access_policy='demo')
    other = Conversation(title='Unjoined', slug='elsewhere', polis_id='another123')
    joined = _join(participant, conversation, 'pseudonym-one', 2, 4)
    _join(participant, archived, 'pseudonym-two')
    _join(participant, demo, 'pseudonym-three', 1, 2, 3, 4, 5)
    outsider = _join(admin_participant, conversation, 'pseudonym-four', 7)
    _join(admin_participant, other, 'pseudonym-five', 1, 2, 3)
    _receipt(joined, 'ok')
    _receipt(joined, 'replay')
    _receipt(joined, 'pending', completed=False)
    _receipt(joined, 'original', kind='new')
    _receipt(outsider, 'other')
    card = FeaturedStatement(conversation=conversation, polis_statement_id=8)
    different = FeaturedStatement(conversation=archived, polis_statement_id=8)
    their_argument = Argument(featured_statement=card, proposer_pseudonym=outsider.pseudonym,
                              body='Private text', side='con')
    db.session.add_all([
        Argument(featured_statement=card, proposer_pseudonym=joined.pseudonym,
                 body='This counts', side='pro'),
        Argument(featured_statement=different, proposer_pseudonym=joined.pseudonym,
                 body='Wrong consultation', side='con'),
        Argument(featured_statement=card, body='Seed', side='pro'),
        ArgumentVote(argument=their_argument, participant_id=participant.id),
    ])
    db.session.commit()

    with patch('app.PolisServerClient.get_own_reaction_counts', return_value={
        conversation.polis_id: 8, 'second123': 2, 'earlier123': 0,
    }) as reactions:
        response = auth_client.get(URL)
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    here = _conversation_subject(participant.xid, conversation)
    there = _conversation_subject(participant.xid, archived)
    assert here != there
    reactions.assert_called_once_with({
        conversation.polis_id: here, 'second123': here, 'earlier123': there,
    })
    # Exact shape: no ids, pseudonyms, usernames, texts, subjects, choices or activity times.
    assert response.get_json() == {'data': {'consultations': [
        {'title': archived.title, 'href': '/c/earlier', 'phases': ['closed'], 'paused': False,
         'counts': {'reactions': 0, 'statements': 0, 'arguments': 0}},
        {'title': conversation.title, 'href': '/c/test-conv', 'phases': ['submission'],
         'paused': False, 'counts': {'reactions': 10, 'statements': 3, 'arguments': 1}},
    ]}}
    assert AuditEvent.query.count() == 0


def test_site_admin_has_no_way_to_select_another_person(admin_client, participant, conversation):
    _join(participant, conversation, 'private-otter', 12)
    db.session.commit()
    with patch('app.PolisServerClient.get_own_reaction_counts') as counts:
        assert admin_client.get(URL).get_json() == {'data': {'consultations': []}}
        for field in ('username', 'participantId', 'pseudonym', 'space'):
            result = admin_client.get(URL, query_string={field: 'private-otter'})
            assert result.status_code == 400
            assert 'private-otter' not in result.text
        counts.assert_not_called()


@pytest.mark.parametrize('kind', ['guest', 'practice', 'voucher', 'single'])
def test_only_multi_consultation_wikimedia_accounts_may_read(client, conversation, kind):
    if kind != 'guest':
        person = Participant(
            xid=_xid(71), is_demo=kind == 'practice',
            mw_username='Wikimedia name' if kind != 'voucher' else None,
            account_kind=ACCOUNT_KIND_VOUCHER if kind == 'voucher' else 'wikimedia',
            conversation_id=conversation.id,
        )
        _join(person, conversation, 'private-otter')
        db.session.commit()
        with client.session_transaction() as session:
            session['xid'] = person.xid
            if kind == 'practice':
                session['demo_conversation_id'] = conversation.id
    response = client.get(URL)
    assert response.status_code == (401 if kind == 'guest' else 403)
    assert 'private-otter' not in response.text


@pytest.mark.parametrize('case', ['unbound', 'missing', 'offline', 'duplicate'])
def test_an_unknown_reaction_count_does_not_erase_local_counts(
    app, auth_client, participant, conversation, case,
):
    app.config.update(PARTICIAPI_SUB_SECRET='' if case == 'unbound' else 'secret',
                      POLIS_DATABASE_URL='configured')
    conversation.phase6_polis_conversation_id = (
        conversation.polis_id if case == 'duplicate' else 'second123')
    _join(participant, conversation, 'my-otter', 4)
    db.session.commit()
    result = [(conversation.polis_id, 8)] if case == 'missing' else None
    with patch('app.PolisServerClient._pg_query', return_value=result) as query:
        response = auth_client.get(URL)
    assert response.get_json()['data']['consultations'][0]['counts'] == {
        'reactions': None, 'statements': 1, 'arguments': 0}
    assert query.call_count == (0 if case in ('unbound', 'duplicate') else 1)


@pytest.fixture
def polis_tables():
    # Adapt Postgres array inputs only. Execute the actual joins and aggregates.
    conn = sqlite3.connect(':memory:')
    conn.executescript("""
        CREATE TABLE requested (zinvite, subject);
        CREATE TABLE zinvites (zinvite, zid);
        INSERT INTO zinvites VALUES ('abc123', 1), ('def456', 2), ('ghi789', 3);
        CREATE TABLE particiapi_users (subject, issid, uid);
        INSERT INTO particiapi_users VALUES ('mine', 4, 17), ('mine', 5, 23), ('second', 4, 43);
        CREATE TABLE particiapi_issuers (issid, issuer);
        INSERT INTO particiapi_issuers VALUES (4, 'wiki-polis'), (5, 'other');
        CREATE TABLE participants (uid, zid, pid);
        INSERT INTO participants VALUES (17, 1, 0), (23, 1, 1), (43, 2, 2), (43, 1, 3);
        CREATE TABLE conversations (zid, owner);
        INSERT INTO conversations VALUES (1, 99), (2, 43);
        CREATE TABLE picks (zinvite, tid, informed, informed_tid);
    """)

    def query(sql, params, label, *, timeout_ms, log_error_text):
        assert timeout_ms == 2000 and not log_error_text
        keys, subjects, issuer, *listed = params
        conn.execute('DELETE FROM requested')
        conn.execute('DELETE FROM picks')
        conn.executemany('INSERT INTO requested VALUES (?, ?)', zip(keys, subjects))
        conn.executemany('INSERT INTO picks VALUES (?, ?, ?, ?)', zip(*listed))
        sql = sql.replace('UNNEST(%s::text[], %s::text[]) AS r(zinvite, subject)', 'requested r')
        sql = sql.replace(
            'UNNEST(%s::text[], %s::int[], %s::text[], %s::int[])\n'
            '            AS selection(zinvite, tid, informed, informed_tid)', 'picks')
        return conn.execute(sql.replace('%s', '?'), (issuer,)).fetchall()

    yield conn, query
    conn.close()


def test_polis_returns_only_deliberate_counts_per_round(polis_tables):
    # There is deliberately no vote-value column to read.
    conn, query = polis_tables
    conn.executescript("""
        CREATE TABLE comments (zid, tid, pid);
        INSERT INTO comments VALUES (1, 0, 0), (1, 1, 1), (1, 2, 1), (1, 3, 3), (2, 1, 4);
        CREATE TABLE votes_latest_unique (zid, tid, pid);
        INSERT INTO votes_latest_unique VALUES (1, 0, 0), (1, 1, 0), (1, 1, 0), (1, 2, 0),
            (1, 3, 1), (1, 1, 3), (2, 1, 2);
    """)

    client = PolisServerClient('', '', '', 'configured')
    with patch.object(client, '_pg_query', side_effect=query) as read:
        result = client.get_own_reaction_counts({
            'abc123': 'mine', 'def456': 'second', 'ghi789': 'no-history',
            'bad input': 'ignored', 'jkl012': None,
        })
        assert result == {'abc123': 2, 'def456': 0, 'ghi789': 0}
        assert read.call_count == 1
        assert read.call_args.args[1][0] == ['abc123', 'def456', 'ghi789']


def _publish(conv, selection, *, publication='final', listed=True):
    row = {'statementId': selection.polis_statement_id, 'featuredStatementId': selection.id,
           'statement': 'Do not echo this wording'}
    report = {'publication': publication, 'resultsAvailable': True, 'statements': [row],
              'moderation': {'excludedParticipants': 0}}
    db.session.add(PublishedReport(conversation_id=conv.id, full_payload=report,
                                   public_payload=report if listed else {**report, 'statements': []}))
    db.session.commit()


@pytest.mark.parametrize('case', [
    'original', 'rewording', 'informed', 'still_open', 'not_confirmed', 'no_report',
    'preview', 'replaced', 'someone_else', 'missing_mapping', 'not_approved', 'unbound',
    'mismatched_id', 'wrong_selection', 'malformed', 'blank',
])
def test_featured_is_private_and_requires_the_latest_public_selection(
    app, auth_client, participant, conversation, case,
):
    app.config['PARTICIAPI_SUB_SECRET'] = '' if case == 'unbound' else 'bound'
    if case != 'still_open':
        conversation.active = False
        conversation.closed_at = datetime(2026, 1, 1)
    if case in ('informed', 'missing_mapping'):
        conversation.phase6_polis_conversation_id = 'second123'
    if case == 'rewording':
        _receipt(_join(participant, conversation, 'private-otter'), 'derivative')
    else:
        _join(participant, conversation, 'private-otter', 12 if case == 'someone_else' else 9)
    card = FeaturedStatement(conversation=conversation, polis_statement_id=9,
                             confirmed_by_admin=case != 'not_confirmed',
                             phase6_polis_statement_id=0 if case == 'informed' else None)
    db.session.add(card)
    db.session.commit()
    if case != 'no_report':
        _publish(conversation, card, publication='preview' if case == 'preview' else 'final')
    if case == 'replaced':
        _publish(conversation, card, listed=False)
    if case in ('mismatched_id', 'wrong_selection', 'malformed', 'blank'):
        report = PublishedReport.query.one()
        row, = report.public_payload['statements']
        overrides = {
            'mismatched_id': {'statementId': 12}, 'wrong_selection': {'featuredStatementId': 999},
            'malformed': {'statementId': []}, 'blank': {'statement': ''},
        }
        report.public_payload = {**report.public_payload, 'statements': [{**row, **overrides[case]}]}
        db.session.commit()
    approved = set() if case == 'not_approved' else {conversation.polis_id}
    with patch('app.PolisServerClient.get_own_featured_rounds', return_value=approved) as check:
        response = auth_client.get(URL)
    assert response.status_code == 200
    item, = response.get_json()['data']['consultations']
    if case in ('original', 'informed', 'rewording'):
        assert item.pop('statementFeatured') is True
        assert item.pop('recognitionSlug') == conversation.slug
    assert set(item) == {'title', 'href', 'phases', 'paused', 'counts'}
    assert 'private-otter' not in response.text and 'Do not echo' not in response.text
    if case in ('original', 'informed', 'rewording', 'not_approved'):
        pairs, subjects = check.call_args.args
        assert pairs == [(conversation.polis_id, 9, conversation.phase6_polis_conversation_id,
                          card.phase6_polis_statement_id)]
        assert subjects[conversation.polis_id] == _conversation_subject(participant.xid, conversation)
    else:
        check.assert_not_called()
    assert AuditEvent.query.count() == 0


def test_featured_checks_live_authorship_and_approval_in_both_rounds(polis_tables):
    conn, query = polis_tables
    conn.executescript("""
        CREATE TABLE comments (zid, tid, pid, active, mod, is_seed, is_meta);
        INSERT INTO comments VALUES
          (1, 0, 0, 1, 1, 0, 0), (1, 1, 1, 1, 1, 0, 0), (1, 2, 0, 1, -1, 0, 0),
          (1, 3, 0, 1, 0, 0, 0), (1, 4, 0, 0, 1, 0, 0), (1, 5, 0, 1, 1, 1, 0),
          (1, 6, 0, 1, 1, 0, 1), (2, 0, 9, 1, -1, 1, 0), (2, 1, 9, 1, 1, 1, 0);
    """)

    client = PolisServerClient('', '', '', 'configured')
    subjects = {'abc123': 'mine'}
    with patch.object(client, '_pg_query', side_effect=query):
        for tid in range(8):
            matched = client.get_own_featured_rounds([('abc123', tid, None, None)], subjects)
            assert matched == ({'abc123'} if tid == 0 else set())
        for mapped in range(3):
            matched = client.get_own_featured_rounds([('abc123', 0, 'def456', mapped)], subjects)
            assert matched == ({'abc123'} if mapped == 1 else set())
    with patch.object(client, '_pg_query', return_value=None):
        assert client.get_own_featured_rounds([('abc123', 0, None, None)], subjects) == set()


def test_recognition_is_explicit_scoped_rechecked_and_revocable(
        app, auth_client, participant, conversation, admin_participant):
    from db import RecognitionLink
    from flask import g
    from tests.conftest import login

    # This fixture holds one application context across several independent browsers.
    @app.before_request
    def clear_test_actor():
        g.pop('participant', None)

    admin_client = app.test_client()
    login(admin_client, admin_participant.mw_username)

    app.config['PARTICIAPI_SUB_SECRET'] = 'bound'
    conversation.active = False
    conversation.closed_at = datetime(2026, 1, 1)
    _join(participant, conversation, 'private-otter', 9, 10)
    _join(admin_participant, conversation, 'different-otter')
    cards = [FeaturedStatement(conversation=conversation, polis_statement_id=tid,
                               confirmed_by_admin=True) for tid in (9, 10)]
    db.session.add_all(cards)
    db.session.flush()
    payload = {'publication': 'final', 'resultsAvailable': True,
               'moderation': {'excludedParticipants': 0},
               'statements': [{'statementId': card.polis_statement_id,
                               'featuredStatementId': card.id, 'statement': f'Archived {i}'}
                              for i, card in enumerate(cards)]}
    db.session.add(PublishedReport(conversation_id=conversation.id, full_payload=payload,
                                   public_payload=payload))
    db.session.commit()
    url = f'{URL}/{conversation.slug}/recognition'
    link = '/api/v1/recognition'
    visitor = app.test_client()
    with patch('app.PolisServerClient.get_own_featured_matches',
               return_value={(conversation.polis_id, 9)}) as matches:
        item, = auth_client.get(url).get_json()['data']['items']
        assert 'token' not in item and item['selectionId'] == cards[0].id
        assert admin_client.get(url).get_json()['data']['items'] == []
        body = dict(action='share', selectionId=item['selectionId'], preview=item['preview'],
                    confirmDisclosure=True)
        for override in [{'confirmDisclosure': False}, {'confirmDisclosure': 1},
                         {'selectionId': True}, {'username': 'Another'}]:
            assert auth_client.put(url, json={**body, **override}).status_code == 400
        for override in [{'preview': 'f' * 64}, {'selectionId': cards[1].id}]:
            assert auth_client.put(url, json={**body, **override}).status_code == 409
        assert admin_client.put(url, json=body).status_code == 409
        assert RecognitionLink.query.count() == 0
        for _ in range(2):
            assert auth_client.put(url, json=body).status_code == 200
        shared, = auth_client.get(url).get_json()['data']['items']
        token = shared['token']
        assert RecognitionLink.query.one().token == token
        assert visitor.get(link + '?token=' + token).status_code == 404

        def read():
            return visitor.get(link, headers={'X-Recognition-Link': token})

        result = read()
        assert result.headers['Cache-Control'] == 'no-store'
        assert result.get_json() == {'data': {'title': conversation.title,
            'username': participant.mw_username, 'statement': 'Archived 0'}}
        # A visitor using a code elsewhere can open this public credit without
        # switching accounts, but the author's controls remain private.
        other = Conversation(title='Codes', slug='other-room', polis_id='other-room')
        db.session.add(other)
        db.session.flush()
        visitor_account = Participant(xid=_xid(71), account_kind=ACCOUNT_KIND_VOUCHER,
                                      conversation_id=other.id)
        db.session.add(visitor_account)
        db.session.commit()
        code_reader = app.test_client()
        with code_reader.session_transaction() as session:
            session['xid'] = visitor_account.xid
        assert code_reader.get(link).status_code == 404
        assert code_reader.get(link, headers={'X-Recognition-Link': token}).get_json() == result.get_json()
        assert code_reader.get(url).status_code == 403
        assert code_reader.put(url, json=body).status_code == 403
        with code_reader.session_transaction() as session:
            assert session['xid'] == visitor_account.xid
        revoke = {'action': 'revoke', 'selectionId': item['selectionId']}
        assert admin_client.put(url, json=revoke).status_code == 200
        assert read().status_code == 200
        old = participant.mw_username
        participant.mw_username = 'New wiki name'
        db.session.commit()
        assert read().status_code == 404
        participant.mw_username = old
        db.session.commit()
        matches.return_value = set()
        assert read().status_code == 404
        matches.return_value = {(conversation.polis_id, 9)}
        db.session.add(PublishedReport(conversation_id=conversation.id, full_payload=payload,
                                       public_payload=payload))
        db.session.commit()
        assert read().status_code == 404
        expired, = auth_client.get(url).get_json()['data']['items']
        assert expired['shared'] and 'token' not in expired
        assert auth_client.put(url, json=body).status_code == 409
        matches.side_effect = AssertionError('Withdrawal must work offline')
        assert auth_client.put(url, json=revoke).status_code == 200
        assert RecognitionLink.query.count() == 0
        assert read().status_code == 404


@pytest.mark.parametrize('source', ['explore', 'informed', 'full', 'public', 'missing', 'invalid'])
def test_unavailable_report_hides_recognition_but_keeps_revocation(
    app, auth_client, participant, conversation, source,
):
    from db import RecognitionLink

    app.config['PARTICIAPI_SUB_SECRET'] = 'bound'
    conversation.active = False
    conversation.closed_at = datetime(2026, 1, 1)
    _join(participant, conversation, 'private-otter', 9)
    card = FeaturedStatement(conversation=conversation, polis_statement_id=9, confirmed_by_admin=True)
    db.session.add(card)
    db.session.flush()
    _publish(conversation, card)
    report = PublishedReport.query.one()
    # A withheld count on an older public version is permitted with a verified full copy.
    report.public_payload = {**report.public_payload, 'moderation': {'excludedParticipants': None}}
    db.session.commit()
    url = f'{URL}/{conversation.slug}/recognition'
    link = '/api/v1/recognition'
    visitor = app.test_client()
    with patch('app.PolisServerClient.get_own_featured_matches',
               return_value={(conversation.polis_id, 9)}) as matches:
        item, = auth_client.get(url).get_json()['data']['items']
        body = dict(action='share', selectionId=card.id, preview=item['preview'], confirmDisclosure=True)
        assert auth_client.put(url, json=body).status_code == 200
        headers = {'X-Recognition-Link': RecognitionLink.query.one().token}
        assert visitor.get(link, headers=headers).status_code == 200
        if source == 'explore':
            conversation.report_filter_snapshot = {'explore_filter': {'excluded_pids': [1]}}
        elif source == 'informed':
            conversation.report_filter_snapshot = {'excluded_pids': [2]}
        elif source == 'public':
            report.public_payload = {**report.public_payload, 'moderation': {'excludedParticipants': 2}}
        elif source == 'missing':
            report.full_payload = {}
        else:
            report.full_payload = {'moderation': {'excludedParticipants': 1 if source == 'full' else False}}
        db.session.commit()
        matches.reset_mock()
        assert visitor.get(link, headers=headers).status_code == 404
        assert auth_client.put(url, json=body).status_code == 409
        assert auth_client.get(url).get_json()['data']['items'] == [
            {'selectionId': card.id, 'shared': True},
        ]
        consultation, = auth_client.get(URL).get_json()['data']['consultations']
        assert 'statementFeatured' not in consultation
        assert consultation['recognitionSlug'] == conversation.slug
        assert auth_client.put(url, json={'action': 'revoke', 'selectionId': card.id}).status_code == 200
        assert RecognitionLink.query.count() == 0
        assert visitor.get(link, headers=headers).status_code == 404
        matches.assert_not_called()
