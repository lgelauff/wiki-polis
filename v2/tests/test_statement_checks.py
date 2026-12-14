"""The Check step's checks (#559 part a): advice per criterion, by language, nothing stored."""

import logging
from unittest.mock import patch

import pytest

from db import AuditEvent, CommandReceipt, db
from services import statement_checks
from tests.test_explore_api import _join


@pytest.mark.parametrize('text', ['Should meetings be shorter?', 'Moeten vergaderingen korter？'])
def test_a_question_is_noticed_in_any_language(text):
    assert statement_checks.run('question', text, 'nl').noticed


@pytest.mark.parametrize(('text', 'without'), [
    ('Suggested rewording: meetings should be shorter.', 'meetings should be shorter.'),
    ('Meetings should be shorter (I think)', 'Meetings should be shorter'),
    ('Mijn mening: ijs moet goedkoper.', 'ijs moet goedkoper.'),
])
def test_a_label_or_remark_is_noticed_with_the_text_without_it(text, without):
    finding = statement_checks.run('label', text, 'en')
    assert finding.noticed and finding.suggestion == without


@pytest.mark.parametrize('text', [
    'Meetings should end by 17:00 sharp.',
    'See https://example.org for the rules.',
    'Cars should be banned (in city centres on weekdays).',
])
def test_a_claim_with_a_time_a_link_or_a_long_bracket_is_no_label(text):
    assert not statement_checks.run('label', text, 'en').noticed


@pytest.mark.parametrize(('criterion', 'flagged', 'plain'), [
    ('one-claim', 'Meetings should be shorter and budgets should be public.',
     'Meetings should be shorter.'),
    ('neutral', 'The corrupt committee should resign.', 'The committee should resign.'),
    ('specific', 'Meetings should be better.', 'Meetings should end by 17:00.'),
    ('title', 'Better meetings', 'Meetings should be shorter.'),
])
def test_each_english_check_flags_its_case_and_passes_a_plain_claim(criterion, flagged, plain):
    assert statement_checks.run(criterion, flagged, 'en').noticed
    assert not statement_checks.run(criterion, plain, 'en').noticed


def test_english_checks_are_not_offered_for_another_language():
    # Catches a Dutch four-word statement being called a title (facts: false alarm).
    assert statement_checks.available('nl') == ['question', 'label']
    assert statement_checks.run('title', 'Meer bronnen voor artikelen', 'nl') is None
    assert statement_checks.available('en-GB') == list(statement_checks.CRITERIA)
    assert statement_checks.available('en_GB') == list(statement_checks.CRITERIA)


def _check(client, criterion, body):
    return client.post(f'/api/v1/conversations/test-conv/statement-checks/{criterion}', json=body)


def test_a_participant_gets_an_answer_and_nothing_is_stored_or_logged(
    auth_client, participant, conversation, caplog,
):
    _join(participant, conversation)
    before = (AuditEvent.query.count(), CommandReceipt.query.count())
    caplog.set_level(logging.DEBUG)
    with patch('app.polis_http.post') as upstream_post:
        response = _check(auth_client, 'question', {'text': 'Should meetings be secret?'})
    assert response.status_code == 200
    assert response.get_json()['data'] == {
        'criterion': 'question', 'noticed': True, 'suggestion': None,
    }
    upstream_post.assert_not_called()
    assert (AuditEvent.query.count(), CommandReceipt.query.count()) == before
    assert 'secret' not in caplog.text


def test_a_check_not_run_for_the_language_is_not_found(auth_client, participant, conversation):
    _join(participant, conversation)
    conversation.language = 'nl'
    db.session.commit()
    assert _check(auth_client, 'neutral', {'text': 'Het is schandalig'}).status_code == 404
    assert _check(auth_client, 'nonsense', {'text': 'x'}).status_code == 404
    assert _check(auth_client, 'question', {'text': 'Is het?'}).status_code == 200


@pytest.mark.parametrize('body', [{}, {'text': ''}, {'text': 5}, {'text': 'x', 'extra': 1},
                                  {'text': 'x' * 281}])
def test_the_draft_is_validated(auth_client, participant, conversation, body):
    _join(participant, conversation)
    assert _check(auth_client, 'question', body).status_code == 400


def test_someone_not_signed_in_is_refused(client, conversation):
    assert _check(client, 'question', {'text': 'Is it?'}).status_code == 401
