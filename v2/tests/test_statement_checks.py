"""The Check step's checks (#559 part a): advice per criterion, by language, nothing stored."""

import json
import logging
import sqlite3
from contextlib import closing
from unittest.mock import MagicMock, patch

import pytest

from db import AuditEvent, CommandReceipt, StatementProvenance, db
from polis_admin import PolisServerClient
from services import similar_statements, statement_checks
from tests.test_explore_api import _join


@pytest.mark.parametrize('text', ['Should meetings be shorter?', 'Moeten vergaderingen korter？'])
def test_a_question_is_noticed_in_any_language(text):
    assert statement_checks.run('question', text, 'nl').noticed


@pytest.mark.parametrize(('language', 'text', 'without'), [
    ('en', 'Suggested rewording: meetings should be shorter.', 'meetings should be shorter.'),
    ('en', 'Meetings should be shorter (I think)', 'Meetings should be shorter'),
    ('nl', 'Mijn mening: ijs moet goedkoper.', 'ijs moet goedkoper.'),
])
def test_a_label_or_remark_is_noticed_with_the_text_without_it(language, text, without):
    finding = statement_checks.CRITERIA['label'].run(text, language)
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
    assert statement_checks.available('nl') == ['question', 'framing', 'contact', 'topic']
    assert statement_checks.run('title', 'Meer bronnen voor artikelen', 'nl') is None
    offered = [name for name in statement_checks.CRITERIA if name not in statement_checks.PAUSED]
    assert statement_checks.available('en-GB') == offered
    assert statement_checks.available('en_GB') == offered


def test_direct_hints_leave_the_paused_rules_off():
    assert statement_checks.available('en') == ['question', 'framing', 'contact', 'topic']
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
    # Dutch has its own label cues.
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


def _stats_db(buckets=None, *, side_effect=None):
    """Run the candidate query locally, translating only the PostgreSQL array syntax."""
    server = PolisServerClient('', '', '', db_url='postgresql://test.invalid/polis')

    def query(sql, params, label, **kwargs):
        if buckets is None:
            return None
        zinvite, siblings, tids, limit = params
        sql = sql.replace('= ANY(%s)', 'IN (SELECT value FROM json_each(%s))').replace('%s', '?')
        with closing(sqlite3.connect(':memory:')) as conn:
            conn.execute('CREATE TABLE zinvites (zid, zinvite)')
            conn.execute('INSERT INTO zinvites VALUES (1, ?)', (zinvite,))
            conn.execute('CREATE TABLE comments (zid, tid, txt, mod, active)')
            conn.executemany('INSERT INTO comments VALUES (1, ?, ?, ?, TRUE)', (
                (row['tid'], row['txt'], mod)
                for mod, rows in zip((0, 1, -1), buckets) for row in rows
            ))
            return conn.execute(sql, (zinvite, siblings, json.dumps(tids), limit)).fetchall()

    server._pg_query = MagicMock(side_effect=side_effect or query)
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


def test_a_near_copy_of_a_long_statement_scores_as_one():
    from app import _char_similarity
    from services import similar_statements as s
    text = ('A council should publish the reasons for each planning decision within ten working '
            'days, in plain language, and let every resident comment on them before the plan is '
            'final. It should also explain what changed after the comments and who decided it.')
    copy = text.replace('ten working days', 'two weeks')
    assert len(copy) > 200
    assert s.closest(copy, [s.Candidate(1, text)], 0.9) is not None
    assert _char_similarity(copy, text) > 0.9


def test_a_name_after_many_titles_is_found_quickly():
    from time import perf_counter
    start = perf_counter()
    for language in ('en', 'nl', 'fr'):
        for unit in ('Dr. ', 'dr ', 'Prof. Dr. de ', 'dr.' + ' ' * 40):
            statement_checks.run('topic', (unit * 5_000)[:20_000] + '!', language)
    assert perf_counter() - start < 5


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


def test_disabled_and_empty_comparisons_skip_postgres(auth_client, participant, conversation, app):
    _join(participant, conversation)
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = 0
    app.config['STATEMENT_SIBLING_MIN_SIMILARITY'] = 0.8
    with patch('app._polis_server_client') as server:
        for body in ({'text': 'New statement'}, {'text': 'Rewording', 'derivedFromStatementId': 5}):
            assert not _check(auth_client, 'similar', body).get_json()['data']['noticed']
    server.assert_not_called()


def test_candidate_read_is_bounded_and_never_sends_the_draft(
    auth_client, participant, conversation, app, monkeypatch,
):
    _join(participant, conversation)
    monkeypatch.setattr(similar_statements, 'MAX_CANDIDATES', 2)
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = 0.8
    draft = 'A private draft'
    server = _stats_db(_buckets(
        pending=[(3, 'Unrelated')], approved=[(1, draft), (2, 'Other')], hidden=[(4, draft)],
    ))
    with patch('app._polis_server_client', return_value=server):
        response = _check(auth_client, 'similar', {'text': draft})
    assert not response.get_json()['data']['noticed']
    query = server._pg_query.call_args
    assert 'votes' not in query.args[0]
    assert query.args[1] == (conversation.polis_id, False, [], 2)
    assert query.kwargs == {'timeout_ms': 500, 'log_error_text': False}
    assert [row.tid for row in server.get_similarity_candidates(conversation.polis_id)] == [3, 2]


def test_only_the_newest_sibling_ids_reach_the_statistics_database(
    auth_client, participant, conversation, app, monkeypatch,
):
    _join(participant, conversation)
    monkeypatch.setattr(similar_statements, 'MAX_CANDIDATES', 2)
    app.config['STATEMENT_SIBLING_MIN_SIMILARITY'] = 0.8
    db.session.add_all([
        StatementProvenance(conversation_id=conversation.id, polis_statement_id=tid,
                            derived_from_tid=parent)
        for tid, parent in ((2, 1), (3, 1), (4, 1), (5, 2))
    ])
    db.session.commit()
    server = _stats_db(_buckets())
    with patch('app._polis_server_client', return_value=server):
        _check(auth_client, 'similar', {'text': 'Rewording', 'derivedFromStatementId': 1})
    assert server._pg_query.call_args.args[1] == (conversation.polis_id, True, [4, 3], 2)


def test_scoring_stops_at_the_candidate_limit(monkeypatch):
    monkeypatch.setattr(similar_statements, 'MAX_CANDIDATES', 2)

    def candidates():
        yield similar_statements.Candidate(3, 'Unrelated')
        yield similar_statements.Candidate(2, 'Other')
        pytest.fail('A check consumed a candidate beyond its bound')

    assert similar_statements.closest('Draft', candidates(), 0.8) is None


def test_a_scoring_timeout_drops_the_partial_result():
    rows = [similar_statements.Candidate(2, 'Draft.'), similar_statements.Candidate(1, 'Draft')]
    with patch('services.similar_statements.monotonic', side_effect=[0, 0, 1]):
        assert similar_statements.closest('Draft', rows, 0.8) is None


def test_the_newest_exact_match_stops_the_search():
    def candidates():
        yield similar_statements.Candidate(3, 'Draft.')
        yield similar_statements.Candidate(2, 'DRAFT')
        pytest.fail('No older match can beat a perfect score')

    match = similar_statements.closest('Draft', candidates(), 0.8)
    assert match == similar_statements.Match(2, 'DRAFT', 1)


@pytest.mark.parametrize(('language', 'text'), [
    ('en-GB', 'Dr Lane, please reconsider the fee.'),
    ('en', 'Councillor de Vries, please reconsider the fee.'),
    ('nl_BE', 'Wethouder Van der Laan, please reconsider the fee.'),
    ('fr-CA', 'Mme Élodie Martin, please reconsider the fee.'),
    ('fr', 'Je m’appelle Anne-Marie Martin. please reconsider the fee.'),
])
def test_explicit_name_cues_offer_a_copy_without_the_name(language, text):
    assert statement_checks.run('topic', text, language) == statement_checks.Finding(
        True, 'please reconsider the fee.')
    assert not statement_checks.run('contact', text, language).noticed


@pytest.mark.parametrize(('language', 'text'), [
    ('en', 'She is dishonest.'),
    ('en', 'They only want power.'),
    ('nl', 'Hij wil alleen maar stemmen.'),
    ('nl', 'Ze zijn lui.'),
    ('fr', 'Elle est malhonnête.'),
    ('fr-CA', 'Ils veulent seulement le pouvoir.'),
])
def test_comments_on_motives_or_character_are_advice_without_a_rewrite(language, text):
    assert statement_checks.run('topic', text, language) == statement_checks.Finding(True)


@pytest.mark.parametrize(('language', 'text'), [
    ('en', 'Alex Morgan should join.'), ('en', 'The West Street Library needs repairs.'),
    ('en', 'We should vote on this.'), ('en', 'The proposal is dishonest.'),
    ('en', 'I think about the library daily.'), ('en', 'Ik vind van wel.'),
    ('nl', 'I disagree with the recommendation.'), ('nl', 'Ik fiets naar het werk.'),
    ('fr', 'Je pense à mes voisins.'), ('fr', 'Drie dagen per week.'),
    ('fr', 'Il faut plus de votes.'), ('fr', 'She is dishonest.'),
])
def test_direct_hints_respect_context_and_the_consultation_language(language, text):
    for name in ('topic', 'framing'):
        assert statement_checks.run(name, text, language) == statement_checks.Finding(False)


@pytest.mark.parametrize(('language', 'text'), [
    ('en', 'Agreed, this could work.'), ('nl', 'Ik denk dat het al kan.'),
    ('nl', 'Daar ben ik het niet mee eens, de fiets is nodig.'),
    ('fr', "Je suis d'accord, ouvrons la porte."),
])
def test_reactions_in_the_supported_language(language, text):
    assert statement_checks.run('framing', text, language).noticed


def test_a_question_in_quotes_only_gets_the_question_hint():
    text = 'I think we should ask “why?”'
    assert statement_checks.run('question', text, 'en').noticed
    assert not statement_checks.run('framing', text, 'en').noticed


@pytest.mark.parametrize(('language', 'text'), [
    ('en', 'Ask Dr Lane for help.'), ('en', 'Councillor de Vries should resign.'),
    ('nl', 'Vraag het aan meneer Jansen of mail hem.'), ('fr', 'Demandez à Mme Martin.'),
    # Stacked titles belong to the name: no text that keeps a part of it (#834).
    ('en', 'Prof. Dr. Rivera should resign.'), ('nl', 'Luister naar Prof. dr. Jansen.'),
])
def test_a_name_inside_a_sentence_gets_the_tip_without_a_text(language, text):
    assert statement_checks.run('topic', text, language) == statement_checks.Finding(True)


def test_multiple_details_yield_one_suggestion_without_reintroducing_a_name():
    text = 'Dr Lane (@helper), open the library. editor@example.org +31 6 1234 5678'
    assert statement_checks.run('topic', text, 'en') == statement_checks.Finding(True)
    assert statement_checks.run('contact', text, 'en') == statement_checks.Finding(
        True, 'open the library.')
    assert statement_checks.run('topic', 'Ms Jones.', 'en') == statement_checks.Finding(True)
    assert statement_checks.run('topic', text, 'de') is None
    assert statement_checks.run('contact', text, 'de').suggestion.startswith('Dr Lane')


def test_topic_review_is_private_and_scoped_to_the_consultation(
    auth_client, participant, conversation, caplog,
):
    _join(participant, conversation)
    conversation.language = 'fr-CA'
    db.session.commit()
    before = (AuditEvent.query.count(), CommandReceipt.query.count())
    caplog.set_level(logging.DEBUG)
    draft = {'text': 'Mme Tremblay, ouvrons la bibliothèque.', 'derivedFromStatementId': 7}
    with patch('app._polis_server_client') as server, patch('app.polis_http.post') as post:
        response = _check(auth_client, 'topic', draft)
        assert response.status_code == 200 and response.cache_control.no_store
        assert response.json['data'] == {
            'criterion': 'topic', 'noticed': True, 'suggestion': 'ouvrons la bibliothèque.',
            'existing': None,
        }
        conversation.language = 'de'
        db.session.commit()
        assert _check(auth_client, 'topic', draft).status_code == 404
        post.assert_not_called()
        server.assert_not_called()
    assert (AuditEvent.query.count(), CommandReceipt.query.count()) == before
    assert 'Tremblay' not in caplog.text


def test_a_paused_rule_error_never_logs_the_text_in_the_exception(conversation, caplog):
    from app import _log_paused_statement_checks

    with patch.object(statement_checks, 'would_notice', side_effect=ValueError('Private submitted text')):
        _log_paused_statement_checks(conversation, 5, 'Private submitted text')
    assert 'paused statement checks failed' in caplog.text
    assert 'Private submitted text' not in caplog.text


@pytest.mark.parametrize(('rule', 'language', 'flagged', 'plain'), [
    ('label', 'en', 'My view: meetings should be open.', 'Open meetings: publish the minutes.'),
    ('label', 'en', 'Stay open (my opinion)', 'Stay open (on Sundays)'),
    ('label', 'nl', 'Mijn mening: elke week vergaderen.', 'Elke week vergaderen (op maandag)'),
    ('label', 'fr', 'Mon avis : ouvrir la salle.', 'Ouvrir la salle [le samedi]'),
    ('neutral', 'en', 'These broken links are ridiculous.', 'Editors should repair broken links.'),
    ('neutral', 'en', 'The process is toxic.', 'The city should collect toxic waste.'),
    ('specific', 'en', 'We need more.', 'We need more admins.'),
    ('one-claim', 'en', 'Fares should fall; routes must expand.', 'Buses and trams should run late.'),
    ('title', 'en', 'The Future of Parks', 'I Think About Parks'),
])
def test_refined_rules_stay_paused(rule, language, flagged, plain):
    assert statement_checks.run(rule, flagged, language) is None
    assert rule in statement_checks.would_notice(flagged, language)
    assert rule not in statement_checks.would_notice(plain, language)
    assert rule not in statement_checks.would_notice(flagged, 'de')


def test_a_failed_optional_rule_neither_exposes_the_draft_nor_reports_a_problem(
    auth_client, participant, conversation, caplog,
):
    _join(participant, conversation)
    draft = 'A private draft for testing'
    with patch.object(statement_checks, 'run', side_effect=ValueError(draft)):
        response = _check(auth_client, 'contact', {'text': draft})
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.json['data'] == {
        'criterion': 'contact', 'noticed': False, 'suggestion': None, 'existing': None,
    }
    assert draft not in caplog.text


def test_the_advertised_check_names_match_the_route_and_explore_contract(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    route = spec['paths']['/conversations/{slug}/statement-checks/{criterion}']
    enum = next(p['schema']['enum'] for p in route['parameters'] if p['name'] == 'criterion')
    explore = spec['components']['schemas']['ExploreState']['properties']['statementChecks']
    assert enum == explore['items']['enum'] == [*statement_checks.CRITERIA, 'similar']
