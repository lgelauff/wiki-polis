"""The Check step's checks (#559 part a): advice per criterion, by language, nothing stored."""

import logging
from unittest.mock import MagicMock, patch

import pytest

from db import AuditEvent, CommandReceipt, StatementProvenance, db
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
    finding = statement_checks.CRITERIA['label'].run(text)
    assert finding.noticed and finding.suggestion == without


@pytest.mark.parametrize('text', [
    'Meetings should end by 17:00 sharp.',
    'See https://example.org for the rules.',
    'Cars should be banned (in city centres on weekdays).',
])
def test_a_claim_with_a_time_a_link_or_a_long_bracket_is_no_label(text):
    assert not statement_checks.CRITERIA['label'].run(text).noticed


@pytest.mark.parametrize(('criterion', 'flagged', 'plain'), [
    ('one-claim', 'Meetings should be shorter and budgets should be public.',
     'Meetings should be shorter.'),
    ('neutral', 'The corrupt committee should resign.', 'The committee should resign.'),
    ('specific', 'Meetings should be better.', 'Meetings should end by 17:00.'),
])
def test_each_english_check_flags_its_case_and_passes_a_plain_claim(criterion, flagged, plain):
    # Paused (not offered), but still built: tested on the rule itself.
    assert statement_checks.CRITERIA[criterion].run(flagged).noticed
    assert not statement_checks.CRITERIA[criterion].run(plain).noticed


def test_english_checks_are_not_offered_for_another_language():
    # Catches a Dutch four-word statement being called a title (facts: false alarm).
    assert statement_checks.available('nl') == ['question', 'framing', 'contact']
    assert statement_checks.run('title', 'Meer bronnen voor artikelen', 'nl') is None
    offered = [name for name in statement_checks.CRITERIA if name not in statement_checks.PAUSED]
    assert statement_checks.available('en-GB') == offered
    assert statement_checks.available('en_GB') == offered


def test_direct_hints_leave_the_paused_rules_off():
    assert statement_checks.available('en') == ['question', 'framing', 'contact']
    for name in statement_checks.PAUSED:
        assert statement_checks.run(name, 'Better meetings', 'en') is None
    # Still built, for when they come back.
    assert statement_checks.CRITERIA['title'].run('Better meetings').noticed


@pytest.mark.parametrize(('language', 'text'), [
    ('en-GB', 'I think meetings should start later.'),
    ('en', 'I disagree, the rule is fine.'),
    ('nl', 'Ik ben het niet eens met dit punt.'),
    ('nl-BE', 'IK VIND dat dit anders moet.'),
    ('nl', 'Ik ben het eens.'),
    ('fr', "Je ne suis pas d’accord."),
    ('fr-CA', "Je pense que les réunions sont trop longues."),
])
def test_direct_openings_get_advice(language, text):
    assert statement_checks.run('framing', text, language).noticed


@pytest.mark.parametrize('text', [
    'I cycle to work every day.', 'I thinkable', 'More bike lanes downtown',
    'I think this is wrong?', 'We should ask what I think.', 'Fiets naar je werk.',
])
def test_experiences_fragments_and_questions_get_no_framing_hint(text):
    assert not statement_checks.run('framing', text, 'en').noticed


def test_framing_is_only_offered_in_supported_languages():
    assert statement_checks.available('de') == ['question', 'contact']
    assert statement_checks.run('framing', 'I think so.', 'de') is None


@pytest.mark.parametrize('detail', [
    'editor+work@example.org', '@editor_2', '@user@server.example', '+31 6 1234 5678',
    '(202) 555-0182', '06 12 34 56 78', '0123456789',
])
def test_contact_details_inside_a_sentence_get_the_tip_without_a_text(detail):
    # Without the detail the sentence would read "Ask for help" or "ask or mail" (#562).
    for text in (f'Ask {detail} for help.', f'For help, ask {detail} or mail @helper.',
                 f'Write to {detail}', f'Meetings are long (ask {detail}).'):
        assert statement_checks.run('contact', text, 'de') == statement_checks.Finding(True)


@pytest.mark.parametrize('text', [
    'Meetings should be shorter. {} @helper', 'Meetings should be shorter ({}).',
    'Meetings ({}) should be shorter.', 'Meetings should be shorter.\n{}',
    'Meetings should be shorter. {}.',
])
def test_contact_details_that_stand_apart_are_left_out_of_the_text(text):
    for detail in ('editor@example.org', '@editor_2', '+31 6 1234 5678'):
        finding = statement_checks.run('contact', text.format(detail), 'de')
        assert finding == statement_checks.Finding(True, 'Meetings should be shorter.')


def test_contact_advice_never_suggests_an_empty_draft_or_guesses_names():
    assert statement_checks.run('contact', '@editor!', 'fr') == statement_checks.Finding(True)
    for text in ['Alex should join.', 'Meet on 2026-10-24.', 'Revenue was 1234567.']:
        assert not statement_checks.run('contact', text, 'en').noticed


def test_would_notice_names_the_paused_checks_for_the_language():
    assert statement_checks.would_notice('Wikipedia should be better.', 'en') == ['specific']
    assert statement_checks.would_notice('Admins should be re-elected every two years.',
                                         'en') == []
    # The English-only rules do not run for Dutch; label runs for every language.
    assert statement_checks.would_notice('Mijn mening: beter overleg', 'nl') == ['label']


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
        'criterion': 'question', 'noticed': True, 'suggestion': None, 'existing': None,
    }
    upstream_post.assert_not_called()
    assert (AuditEvent.query.count(), CommandReceipt.query.count()) == before
    assert 'secret' not in caplog.text


def test_a_check_not_run_for_the_language_is_not_found(auth_client, participant, conversation):
    _join(participant, conversation)
    conversation.language = 'nl'
    db.session.commit()
    assert _check(auth_client, 'neutral', {'text': 'Het is schandalig'}).status_code == 404
    assert _check(auth_client, 'specific', {'text': 'Meetings should be better.'}).status_code == 404
    assert _check(auth_client, 'nonsense', {'text': 'x'}).status_code == 404
    assert _check(auth_client, 'question', {'text': 'Is het?'}).status_code == 200


@pytest.mark.parametrize('body', [{}, {'text': ''}, {'text': 5}, {'text': 'x', 'extra': 1},
                                  {'text': 'x' * 281}])
def test_the_draft_is_validated(auth_client, participant, conversation, body):
    _join(participant, conversation)
    assert _check(auth_client, 'question', body).status_code == 400


def test_someone_not_signed_in_is_refused(client, conversation):
    assert _check(client, 'question', {'text': 'Is it?'}).status_code == 401


# ── Similar statements (#561) ────────────────────────────────────────────────


def _rows(items):
    return [{'tid': tid, 'txt': text} for tid, text in items]


def _buckets(pending=(), approved=(), hidden=()):
    return _rows(pending), _rows(approved), _rows(hidden)


def _stats_db(buckets=None, **kwargs):
    server = MagicMock()
    server.get_statements.configure_mock(return_value=buckets, **kwargs)
    return server


def _similar(client, app, buckets, body, **settings):
    app.config.update({'STATEMENT_DUPLICATE_MIN_SIMILARITY': 0,
                       'STATEMENT_SIBLING_MIN_SIMILARITY': 0, **settings})
    with patch('app._polis_server_client', return_value=_stats_db(buckets)):
        return _check(client, 'similar', body)


def test_similar_is_off_unless_a_threshold_is_set(auth_client, participant, conversation, app):
    _join(participant, conversation)
    response = _similar(auth_client, app, _buckets(approved=[(1, 'Meetings should be short.')]),
                        {'text': 'Meetings should be short!'})
    assert response.status_code == 404


def test_a_new_draft_close_to_an_approved_statement_shows_it(
    auth_client, participant, conversation, app,
):
    _join(participant, conversation)
    response = _similar(auth_client, app, _buckets(approved=[(1, 'Meetings should be short.'),
                                                             (2, 'Budgets should be public.')]),
                        {'text': 'Meetings should be shorter.'},
                        STATEMENT_DUPLICATE_MIN_SIMILARITY=0.8)
    assert response.get_json()['data']['existing'] == {
        'text': 'Meetings should be short.',
    }


def test_a_waiting_statement_is_shown_and_a_rejected_one_never(
    auth_client, participant, conversation, app,
):
    """Owner decision B9-7 (2026-12-14): waiting text is shown; rejected is not compared.
    Catches the answer saying whether the match is waiting (owner, 2026-12-16): text only."""
    _join(participant, conversation)
    waiting = _similar(auth_client, app, _buckets(pending=[(3, 'Meetings should be short.')]),
                       {'text': 'Meetings should be shorter.'},
                       STATEMENT_DUPLICATE_MIN_SIMILARITY=0.8)
    assert waiting.get_json()['data']['existing'] == {
        'text': 'Meetings should be short.',
    }
    # A rejected statement identical to the draft is still never shown.
    rejected = _similar(auth_client, app, _buckets(hidden=[(4, 'Meetings should be shorter.')]),
                        {'text': 'Meetings should be shorter.'},
                        STATEMENT_DUPLICATE_MIN_SIMILARITY=0.8)
    assert rejected.get_json()['data'] == {
        'criterion': 'similar', 'noticed': False, 'suggestion': None, 'existing': None,
    }


def test_a_rewording_is_compared_with_the_other_rewordings_only(
    auth_client, participant, conversation, app,
):
    _join(participant, conversation)
    db.session.add(StatementProvenance(conversation_id=conversation.id, polis_statement_id=6,
                                       derived_from_tid=5, provenance_type='derivative',
                                       link_method='declared'))
    db.session.commit()
    buckets = _buckets(approved=[(5, 'Meetings should be shorter'),
                                 (6, 'Meetings should be shorter.'),
                                 (7, 'Meetings should be shorter')])
    response = _similar(auth_client, app, buckets,
                        {'text': 'Meetings should be shorter', 'derivedFromStatementId': 5},
                        STATEMENT_SIBLING_MIN_SIMILARITY=0.8)
    # 5 (the original) and 7 (not a rewording of 5) are identical to the draft; only 6 is a
    # sibling, so only 6 may come back.
    assert response.get_json()['data']['existing']['text'] == 'Meetings should be shorter.'


def test_case_and_spacing_do_not_hide_a_similar_statement():
    from services import similar_statements as s
    match = s.closest('meetings  SHOULD be shorter',
                      [s.Candidate(1, 'Meetings should be shorter')], 0.95)
    assert match is not None and match.text == 'Meetings should be shorter'


def test_a_bad_row_is_skipped_not_fatal(auth_client, participant, conversation, app):
    _join(participant, conversation)
    buckets = ([], [{'tid': None, 'txt': 'Meetings should be short.'},
                    {'tid': 2, 'txt': 'Meetings should be short.'}], [])
    response = _similar(auth_client, app, buckets, {'text': 'Meetings should be shorter.'},
                        STATEMENT_DUPLICATE_MIN_SIMILARITY=0.8)
    assert response.get_json()['data']['noticed'] is True


def test_a_failing_source_answers_nothing_noticed(auth_client, participant, conversation, app):
    _join(participant, conversation)
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = 0.8
    with patch('app._polis_server_client',
               return_value=_stats_db(side_effect=RuntimeError('down'))):
        response = _check(auth_client, 'similar', {'text': 'Meetings should be shorter.'})
    assert response.status_code == 200
    assert response.get_json()['data']['noticed'] is False


def test_the_fallback_that_lists_everything_as_approved_is_never_used(
    auth_client, participant, conversation, app,
):
    # Without the stats database, Particiapi lists a rejected statement as approved;
    # comparing against it would show a rejected text to the writer.
    _join(participant, conversation)
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = 0.8
    with patch('app._polis_server_client', return_value=_stats_db(None)), \
            patch('app.PolisParticipantClient.get_statements',
                  return_value=_buckets(approved=[(2, 'Meetings should be short.')])):
        response = _check(auth_client, 'similar', {'text': 'Meetings should be short!'})
    assert response.status_code == 200
    assert response.get_json()['data']['noticed'] is False


def test_titles_are_still_paused_and_do_not_repeat_direct_hints():
    for text in ('School lunches', 'Dog personalities', 'The future of pets'):
        assert statement_checks.run('title', text, 'en') is None
        assert 'title' in statement_checks.would_notice(text, 'en-GB')
        assert 'title' not in statement_checks.would_notice(text, 'fr')
    for text in ('Dogs bark', 'Dog Personalities?', 'I Think About Pets', 'I Disagree'):
        assert 'title' not in statement_checks.would_notice(text, 'en')
