"""Correcting a typo in a featured statement between the voting rounds (#600).

Organizers and site admins correct the app's copy only, between the rounds and before the
informed vote exists; every correction is kept, by statement, not by featured selection;
the round-1 text is never written; the Arguments round and the report use the correction;
the log says who corrected which.
"""

from unittest.mock import MagicMock, patch

import pytest

from db import (AdminRole, AuditEvent, FeaturedStatement, Participant, Participation,
                StatementRevision, db)
from services.featured_correction import corrections
from tests.conftest import CONSENTED, _xid, login


@pytest.fixture
def selection(app, conversation):
    conversation.phase_personal_results = True   # Featured selection
    row = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=11,
                            statement_text='We shoud meet less.', confirmed_by_admin=True)
    db.session.add(row)
    db.session.commit()
    return row


def _staff(conversation, role, user_id=55555, name='StaffSam'):
    person = Participant(mw_user_id=user_id, mw_username=name, xid=_xid(user_id))
    db.session.add(person)
    db.session.flush()
    db.session.add(AdminRole(participant_id=person.id, conversation_id=conversation.id,
                             role=role))
    db.session.commit()
    return person


def _participation(conversation, user_id=66666):
    person = Participant(mw_user_id=user_id, mw_username='VoterVi', xid=_xid(user_id))
    db.session.add(person)
    db.session.flush()
    row = Participation(**CONSENTED, participant_id=person.id,
                        conversation_id=conversation.id, pseudonym='test-owl')
    db.session.add(row)
    db.session.commit()
    return row


def _url(conversation, selection):
    return (f'/api/v1/admin/conversations/{conversation.id}'
            f'/featured-selections/{selection.id}/text')


ROUND_1 = {11: 'We shoud meet less.'}


def _correct(client, conversation, selection, text='We should meet less.', live=ROUND_1):
    server = MagicMock()
    with patch('app._polis_server_client', return_value=server), \
            patch('app._statement_text_map', return_value=live), \
            patch('app.polis_http.post') as polis_post, \
            patch('app.polis_http.put', create=True) as polis_put:
        response = client.put(_url(conversation, selection), json={'text': text})
    # The round-1 text in the voting service is never written.
    polis_post.assert_not_called()
    polis_put.assert_not_called()
    assert server.method_calls == []
    return response


def test_an_organizer_corrects_and_every_correction_is_kept(client, conversation, selection):
    organizer = _staff(conversation, 'organizer')
    login(client, organizer.mw_username)

    first = _correct(client, conversation, selection)
    second = _correct(client, conversation, selection, text='We should meet less often.')

    assert first.status_code == 200 and first.get_json()['data']['changed'] is True
    assert second.status_code == 200
    db.session.refresh(selection)
    assert selection.statement_text == 'We should meet less often.'
    assert corrections(db.session, conversation.id)[11] == (
        'We shoud meet less.', 'We should meet less often.')
    revisions = StatementRevision.query.order_by(StatementRevision.id).all()
    assert [(r.old_text, r.new_text, r.actor_participant_id) for r in revisions] == [
        ('We shoud meet less.', 'We should meet less.', organizer.id),
        ('We should meet less.', 'We should meet less often.', organizer.id),
    ]
    audits = AuditEvent.query.filter_by(operation='featured.correct').all()
    assert len(audits) == 2
    # Ids only in the audit trail; the texts live in the revisions.
    assert all('meet' not in str(audit.detail) for audit in audits)
    assert audits[0].detail['statement_id'] == 11


def test_the_same_text_again_changes_nothing(admin_client, conversation, selection):
    response = _correct(admin_client, conversation, selection, text='We shoud meet less.')

    assert response.get_json()['data']['changed'] is False
    assert StatementRevision.query.count() == 0
    assert corrections(db.session, conversation.id) == {}


def test_a_moderator_may_not_correct(client, conversation, selection):
    moderator = _staff(conversation, 'moderator')
    login(client, moderator.mw_username)

    assert _correct(client, conversation, selection).status_code == 403
    assert StatementRevision.query.count() == 0


@pytest.mark.parametrize('flag', ['phase_submission', 'phase_argument_mapping',
                                  'phase_informed_voting'])
def test_refused_while_a_voting_round_is_open(admin_client, conversation, selection, flag):
    setattr(conversation, flag, True)
    db.session.commit()

    response = _correct(admin_client, conversation, selection)

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'correction_closed'
    assert response.get_json()['error']['details'] == {'reason': 'voting_round_open'}
    db.session.refresh(selection)
    assert selection.statement_text == 'We shoud meet less.'


def test_refused_once_the_informed_round_exists(admin_client, conversation, selection):
    conversation.phase_personal_results = False
    conversation.phase_cleanup = True
    conversation.phase6_polis_conversation_id = 'round6'
    db.session.commit()

    response = _correct(admin_client, conversation, selection)

    assert response.status_code == 409
    assert response.get_json()['error']['details'] == {'reason': 'informed_round_started'}


def test_allowed_in_cleanup_before_the_informed_round(admin_client, conversation, selection):
    conversation.phase_personal_results = False
    conversation.phase_cleanup = True
    db.session.commit()

    assert _correct(admin_client, conversation, selection).status_code == 200


@pytest.mark.parametrize('body', [{}, {'text': ''}, {'text': '   '}, {'text': 'x' * 281},
                                  {'text': 3}, {'text': 'ok', 'extra': 1}])
def test_only_a_text_of_1_to_280_characters_is_taken(admin_client, conversation, selection,
                                                     body):
    response = admin_client.put(_url(conversation, selection), json=body)

    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'


def test_the_arguments_round_shows_the_corrected_text(
    admin_client, app, conversation, selection,
):
    _correct(admin_client, conversation, selection)
    conversation.phase_personal_results = False
    conversation.phase_argument_mapping = True
    db.session.commit()

    from app import _build_featured_data
    with app.test_request_context(), \
            patch('app._statement_text_map', return_value={11: 'We shoud meet less.'}):
        rows = _build_featured_data(conversation, _participation(conversation))

    assert [row['text'] for row in rows] == ['We should meet less.']


def test_an_uncorrected_statement_keeps_preferring_the_live_text(app, conversation, selection):
    from app import _build_featured_data
    with app.test_request_context(), \
            patch('app._statement_text_map', return_value={11: 'Live text.'}):
        rows = _build_featured_data(conversation, _participation(conversation))

    assert [row['text'] for row in rows] == ['Live text.']


def test_the_moderation_log_says_who_corrected_which_statement(
    client, conversation, selection,
):
    organizer = _staff(conversation, 'organizer', name='OrganizerOla')
    login(client, organizer.mw_username)
    _correct(client, conversation, selection)

    with patch('app._load_statement_buckets', return_value=None):
        events = client.get('/api/v1/conversations/test-conv/moderation-log').get_json()['data']['events']

    assert [(row['action'], row['statementId'], row['actor'], row['statementText'])
            for row in events] == [('StatementCorrected', 11, 'OrganizerOla', None)]



def test_a_correction_row_shows_the_text_of_a_statement_that_is_shown(
    client, conversation, selection,
):
    organizer = _staff(conversation, 'organizer', name='OrganizerOla')
    login(client, organizer.mw_username)
    _correct(client, conversation, selection)
    buckets = ([], [{'tid': 11, 'txt': 'We shoud meet less.'}], [])

    with patch('app._load_statement_buckets', return_value=buckets):
        events = client.get('/api/v1/conversations/test-conv/moderation-log').get_json()['data']['events']

    # Catches a correction row left without text, which the log page reads as hidden. A
    # statement this reader may see shows its corrected wording.
    assert [(row['action'], row['statementId'], row['statementText'])
            for row in events] == [('StatementCorrected', 11, 'We should meet less.')]

def test_after_two_corrections_the_report_has_the_original_and_the_latest_text(
    admin_client, app, conversation, selection,
):
    # The report diffs the round-1 wording against the latest one, never against the
    # previous correction (owner, 2026-12-20).
    _correct(admin_client, conversation, selection)
    _correct(admin_client, conversation, selection, text='We should meet less often.')
    server = MagicMock()
    server.get_phase6_vote_counts.return_value = None

    from app import _build_explore_results
    with app.test_request_context(), patch('app._polis_server_client', return_value=server):
        rows = _build_explore_results(conversation)['statements']

    assert [(row['original_text'], row['text']) for row in rows] == [
        ('We shoud meet less.', 'We should meet less often.')]


def test_the_moderation_log_lists_each_correction(client, conversation, selection):
    organizer = _staff(conversation, 'organizer', name='OrganizerOla')
    login(client, organizer.mw_username)
    _correct(client, conversation, selection)
    _correct(client, conversation, selection, text='We should meet less often.')

    with patch('app._load_statement_buckets', return_value=None):
        events = client.get('/api/v1/conversations/test-conv/moderation-log').get_json()['data']['events']

    assert [(row['action'], row['statementId']) for row in events] == [
        ('StatementCorrected', 11), ('StatementCorrected', 11)]


def test_the_correction_stays_when_its_audit_cannot_be_written(
    admin_client, conversation, selection,
):
    # record_audit rolls the session back when its own write fails.
    with patch('app.record_audit', side_effect=lambda *args, **kwargs: db.session.rollback()):
        response = _correct(admin_client, conversation, selection)

    assert response.status_code == 200
    db.session.expire_all()
    assert db.session.get(FeaturedStatement, selection.id).statement_text == 'We should meet less.'
    assert StatementRevision.query.count() == 1


def test_a_save_without_an_edit_is_no_correction(admin_client, conversation, selection):
    # The cache holds what the form strips: a trailing space and a Windows line break.
    selection.statement_text = 'We shoud\r\nmeet less. '
    db.session.commit()

    response = _correct(admin_client, conversation, selection, text='We shoud\nmeet less.')

    assert response.get_json()['data']['changed'] is False
    assert StatementRevision.query.count() == 0


def test_a_text_equal_to_another_featured_statement_is_refused(
    admin_client, conversation, selection,
):
    db.session.add(FeaturedStatement(conversation_id=conversation.id, polis_statement_id=12,
                                      statement_text='We should meet less.',
                                      confirmed_by_admin=True))
    db.session.commit()

    response = _correct(admin_client, conversation, selection, text='we should meet LESS.')

    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'duplicate_statement'
    assert StatementRevision.query.count() == 0


def test_the_first_correction_keeps_the_round_1_text_from_the_voting_service(
    admin_client, conversation, selection,
):
    # The cache is empty; Polis has the seed HTML-escaped (before #616).
    selection.statement_text = ''
    db.session.commit()

    _correct(admin_client, conversation, selection, text='Tea and coffee, please.',
             live={11: 'Tea &amp; cofee, please.'})

    assert corrections(db.session, conversation.id)[11].original == 'Tea & cofee, please.'


def test_without_a_round_1_text_nothing_is_corrected(admin_client, conversation, selection):
    selection.statement_text = ''
    db.session.commit()

    response = _correct(admin_client, conversation, selection, live={})

    assert response.status_code == 503
    assert StatementRevision.query.count() == 0


def test_removing_and_selecting_again_keeps_the_correction(
    admin_client, conversation, selection,
):
    # Corrections belong to the statement, not to its selection (owner, 2026-12-20, Q53).
    _correct(admin_client, conversation, selection)
    _correct(admin_client, conversation, selection, text='We should meet less often.')
    base = f'/api/v1/admin/conversations/{conversation.id}'

    assert admin_client.delete(f'{base}/featured-selections/{selection.id}').status_code == 200
    with patch('app._statement_text_and_meta', return_value=(ROUND_1, set())):
        assert admin_client.put(f'{base}/featured-statements/11',
                                json={'source': 'manual'}).status_code == 200

    again = FeaturedStatement.query.filter_by(conversation_id=conversation.id,
                                              polis_statement_id=11).one()
    assert again.statement_text == 'We should meet less often.'
    assert corrections(db.session, conversation.id)[11] == (
        'We shoud meet less.', 'We should meet less often.')
    assert StatementRevision.query.count() == 2


def test_deleting_the_consultation_deletes_its_corrections(
    admin_client, app, conversation, selection,
):
    _correct(admin_client, conversation, selection)

    from app import _delete_local_conversation
    _delete_local_conversation(conversation)
    db.session.commit()

    assert StatementRevision.query.count() == 0


def test_the_workspace_offers_correction_only_in_the_window(
    admin_client, client, conversation, selection,
):
    def can_correct(browser):
        server = MagicMock()
        server.get_featured_candidates.return_value = []
        with patch('app._polis_server_client', return_value=server):
            data = browser.get(
                f'/api/v1/admin/conversations/{conversation.id}/featured-statements',
            ).get_json()['data']
        return data['capabilities']['correctText']

    assert can_correct(admin_client) is True
    conversation.phase_argument_mapping = True
    db.session.commit()
    assert can_correct(admin_client) is False
