"""Lowered report minimums for testing on staging (#741).

The report hides figures about few people. On staging, where a handful of test users take
part, a server setting lowers those minimums so the report can be tried out. Production
ignores the setting: it is read only when the app runs as staging, and every minimum stays
as it is otherwise. A report built with the lowered minimums says so.
"""

import os
from unittest.mock import patch

import pytest
from cachelib.file import FileSystemCache

from app import create_app
from db import FeaturedStatement, PublishedReport, db
import app as app_module
from services import answer_views, meta_report, opinion_results, reporting_rules
from services.intermediate_results import build_intermediate_results
from services.polis_math import OpinionGroup, RoundOpinionMath
from tests.test_published_report_stored import CONFIRMED, _polis, _report

SETTING = 'STAGING_LOWER_REPORT_MINIMUMS'
# Every marker that makes the app staging (app._is_staging_toolforge_app), cleared.
NOT_STAGING = {'TOOL_NAME': '', 'TOOLFORGE_TOOL_NAME': '', 'WIKI_POLIS_ENV': ''}


def _minimums():
    return (reporting_rules.min_total(), reporting_rules.min_group_members(),
            reporting_rules.min_cell(), reporting_rules.min_intermediate_participants(),
            reporting_rules.min_own_responses(), reporting_rules.lowered_minimums())


PRODUCTION = (10, 10, 5, 25, 10, None)
LOWERED = {'responses': 3, 'groupMembers': 3, 'smallCount': 1,
           'intermediateParticipants': 3, 'ownResponses': 3}


def _app(tmp_path, env, **config):
    with patch.dict(os.environ, {'FLASK_DEBUG': '0', 'DEV_LOGIN_USER': '', 'TOOL_TOOLFORGE_API_URL': '',
                                 **NOT_STAGING, **env}):
        return create_app({
            'TESTING': True, 'SECRET_KEY': 'test-secret', 'RATELIMIT_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/test.db',
            'SESSION_TYPE': 'cachelib', 'SESSION_CACHELIB': FileSystemCache(str(tmp_path)),
            **config,
        })


@pytest.mark.parametrize('env', [
    {SETTING: '1'},
    {SETTING: 'true', 'WIKI_POLIS_ENV': 'production'},
    {SETTING: '1', 'TOOL_NAME': 'wiki-polis'},
])
def test_production_ignores_the_setting(tmp_path, env):
    app = _app(tmp_path, env)
    with app.app_context():
        assert _minimums() == PRODUCTION


HOSTS = ['wiki-polis.toolforge.org', 'wiki-polis-dev.toolforge.org']


def test_a_staging_host_in_the_trusted_hosts_alone_lowers_the_minimums(tmp_path):
    app = _app(tmp_path, {SETTING: '1'}, TRUSTED_HOSTS=HOSTS)
    assert app.config['REPORTING_STAGING_MINIMUMS'] is True


def test_the_trusted_hosts_from_the_environment_count_as_staging(tmp_path):
    """As on Toolforge: the staging tool has no other marker, and the app reads the hosts itself."""
    app = _app(tmp_path, {SETTING: '1', 'TRUSTED_HOSTS': 'wiki-polis-dev.toolforge.org'})
    assert app.config['REPORTING_STAGING_MINIMUMS'] is True


@pytest.mark.parametrize('env', [
    {SETTING: '1', 'TOOL_NAME': 'wiki-polis'},
    {SETTING: '1', 'TOOLFORGE_TOOL_NAME': 'wiki-polis'},
    {SETTING: '1', 'WIKI_POLIS_ENV': 'production'},
])
def test_production_wins_over_a_staging_host_in_the_trusted_hosts(tmp_path, env):
    app = _app(tmp_path, env, TRUSTED_HOSTS=HOSTS)
    with app.app_context():
        assert _minimums() == PRODUCTION


def test_the_setting_cannot_be_switched_on_through_the_app_config(tmp_path):
    app = _app(tmp_path, {SETTING: '1'}, REPORTING_STAGING_MINIMUMS=True)
    with app.app_context():
        assert _minimums() == PRODUCTION


@pytest.mark.parametrize('env', [{'WIKI_POLIS_ENV': 'staging'}, {'TOOL_NAME': 'wiki-polis-dev'}])
def test_staging_keeps_the_minimums_without_the_setting(tmp_path, env):
    app = _app(tmp_path, env)
    with app.app_context():
        assert _minimums() == PRODUCTION


@pytest.mark.parametrize('env', [{'WIKI_POLIS_ENV': 'staging'}, {'TOOL_NAME': 'wiki-polis-dev'}])
def test_staging_with_the_setting_lowers_the_minimums(tmp_path, env):
    app = _app(tmp_path, {SETTING: '1', **env})
    with app.app_context():
        assert _minimums() == (3, 3, 1, 3, 3, LOWERED)


def test_outside_an_app_the_minimums_are_unchanged():
    assert _minimums() == PRODUCTION


# ── The lowered minimums reach the report (staging, setting on) ───────────────

# Three test users answered each statement.
THREE = {1: {'n_agree': 2, 'n_disagree': 1, 'n_pass': 0, 'n_voters': 3},
         2: {'n_agree': 1, 'n_disagree': 1, 'n_pass': 1, 'n_voters': 3}}


def _groups(*members):
    votes = {7: {'n_agree': 2, 'n_disagree': 1, 'n_pass': 0, 'n_voters': 3}}
    return RoundOpinionMath(sum(members), tuple(OpinionGroup(m, votes, ()) for m in members), ())


def _publish_three(admin_client, conversation):
    """An Explore-only route in its Report phase, published by a site admin, with three
    responses to each statement."""
    conversation.phase_route = 'no_informed_vote'
    conversation.phase_public_results = True
    db.session.add_all([
        FeaturedStatement(conversation_id=conversation.id, polis_statement_id=tid,
                          statement_text=text, confirmed_by_admin=True)
        for tid, text in ((1, 'One'), (2, 'Two'))
    ])
    db.session.commit()
    with _polis(THREE):
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': CONFIRMED},
        )
    assert response.status_code == 201, response.get_json()
    return PublishedReport.query.filter_by(conversation_id=conversation.id).one()


def test_a_group_of_three_shows_only_with_the_lowered_minimums(app):
    math = _groups(3, 4)
    assert opinion_results.opinion_groups(math, {7: 'Seven'}) == []
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    shown = opinion_results.opinion_groups(math, {7: 'Seven'})
    assert [group['memberCount'] for group in shown] == [3, 4]
    assert not any(group['belowFloor'] for group in shown)


def test_the_meta_table_per_group_uses_the_lowered_minimums(app):
    statements = [{'tid': 7, 'text': 'Meta'}]
    counts = {7: {'n_agree': 4, 'n_disagree': 2, 'n_pass': 0, 'n_voters': 6}}
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    block = meta_report.by_group(statements, _groups(3, 3), counts, participants_excluded=False, banded=False)
    assert block['status'] == 'shown' and block['smallCountLimit'] == 1
    assert block['statements'][0]['status'] == 'shown'
    cells = [cell for group in block['statements'][0]['groups'] for cell in group.values()]
    assert all(cell['display'] == 'exact' for cell in cells)


def test_the_report_and_its_stored_copy_carry_the_lowered_minimums(app, admin_client, conversation):
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    stored = _publish_three(admin_client, conversation)
    for payload in (stored.full_payload, stored.public_payload):
        assert payload['dataAvailability']['lowerMinimums'] == LOWERED
        assert not any(statement['initial']['belowFloor'] for statement in payload['statements'])
    report = _report(admin_client, THREE)
    assert report['frozen'] is True
    assert report['dataAvailability']['lowerMinimums'] == LOWERED
    assert report['dataAvailability']['responseFloor'] == 3


def test_without_the_lowered_minimums_three_responses_stay_hidden(app, admin_client, conversation):
    stored = _publish_three(admin_client, conversation)
    assert 'lowerMinimums' not in stored.full_payload['dataAvailability']
    assert all(statement['initial']['belowFloor'] for statement in stored.full_payload['statements'])
    assert 'lowerMinimums' not in _report(admin_client, THREE)['dataAvailability']


# ── Owner Q10 (2026-12-24): the 25 and 10 minimums follow on staging ────────

def test_intermediate_groups_of_three_people_show_only_with_the_lowered_minimums(app):
    math = _groups(3, 3)
    assert opinion_results.opinion_groups(math, {7: 'Seven'}, intermediate=True) == []
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    shown = opinion_results.opinion_groups(math, {7: 'Seven'}, intermediate=True)
    assert len(shown) == 2
    assert all(group['memberCount'] is None for group in shown)


def test_the_answer_pairs_are_offered_from_three_people_only_with_the_lowered_minimums(app):
    assert not answer_views.breakdown_offered(3)
    assert answer_views.breakdown_offered(25)
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    assert answer_views.breakdown_offered(3)
    assert not answer_views.breakdown_offered(2)


class _Conversation:
    id = 1
    polis_id = 'p1'
    phase6_polis_conversation_id = 'p6'
    slug = 'staging'
    title = 'Staging'


@pytest.mark.parametrize('lowered, own, expected', [
    (False, 3, False), (False, 10, True), (True, 3, True), (True, 2, False),
])
def test_a_participants_own_tables_need_three_responses_only_with_the_lowered_minimums(app, lowered, own, expected):
    app.config['REPORTING_STAGING_MINIMUMS'] = lowered

    class _Client:
        def get_own_response_count(self, conversation_ids, subject):
            return own

    with patch.object(app_module, '_progress_subject', return_value='subject'), \
            patch.object(app_module, '_polis_server_client', return_value=_Client()), \
            app.test_request_context():
        assert app_module._gave_enough_responses_for_tables(_Conversation(), object()) is expected


def _intermediate():
    return build_intermediate_results(
        conversation=_Conversation(), results=None, polis_stats=None,
        self_link='/self', conversation_link='/conversation', about_link='/about',
    )


def test_the_intermediate_results_carry_the_lowered_minimums_only_when_lowered(app):
    assert 'lowerMinimums' not in _intermediate()
    app.config['REPORTING_STAGING_MINIMUMS'] = True
    assert _intermediate()['lowerMinimums'] == LOWERED
