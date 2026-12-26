"""A round transfer starts over. Only authored setup crosses the boundary."""

from unittest.mock import patch

from db import AuditEvent, Conversation, CopiedStatement, db
from polis_admin import PolisServerError
from tests.test_admin_catalog_api import _creation_body


def _template():
    return dict(homeLanguage='nl', homeWiki='nlwiki', argumentTarget=4,
                round={'version': 1, 'recommendationTier': 'simple', 'shortTitle': 'Brief',
                       'seedStatements': [{'text': 'A seed', 'meta': True}]})


def _managed(app):
    app.config.update(POLIS_SERVER_URL='http://polis.test', POLIS_ADMIN_EMAIL='admin@example.org',
                      POLIS_ADMIN_PASSWORD='test-password')


def test_export_and_reimport_only_explicit_settings(app, admin_client, conversation):
    _managed(app)
    conversation.language = 'nl'
    conversation.reminder_wiki = 'nlwiki'
    conversation.short_title = 'Brief'
    conversation.recommended_quantities = {'tier': 'simple', 'argument_target': 4, 'private': 9}
    db.session.add(CopiedStatement(
        conversation_id=conversation.id, polis_statement_id=3, source_conversation_id=99,
        source_statement_id=5, by_participant=True,
    ))
    db.session.commit()
    buckets = ([], [
        {'tid': 0, 'is_seed': True, 'is_meta': True, 'txt': 'A seed', 'pid': 'private'},
        {'tid': 2, 'txt': 'A participant statement'},
        {'tid': 3, 'is_seed': True, 'txt': 'Previously copied participant statement'},
    ], [{'tid': 4, 'is_seed': True, 'txt': 'Rejected seed'}])
    url = f'/api/v1/admin/conversations/{conversation.id}/configuration'
    with patch('app.PolisServerClient.get_statements', return_value=buckets):
        response = admin_client.get(url)
    assert response.status_code == 200 and response.cache_control.no_store
    config = response.get_json()['data']
    assert config == {
        **_template(), 'title': conversation.title, 'slug': conversation.slug,
        'introMarkdown': conversation.intro_text or '', 'outroMarkdown': conversation.outro_text or '',
        'phaseRoute': conversation.phase_route,
    }

    config['slug'] = 'another-round'
    with patch('app.PolisServerClient.create_conversation', return_value='fresh-vote'), \
            patch('app.PolisServerClient.add_seeds_each', return_value=[(True, 1, None, True)]) as seed:
        result = admin_client.post('/api/v1/admin/conversations', json=_creation_body(
            **config, accessPolicy='invite_only', polisId=None,
        ))
    assert result.status_code == 201
    assert result.get_json()['data']['importedSeeds'] == {'copied': 1, 'failed': 0}
    seed.assert_called_once_with('fresh-vote', ['A seed'], metas=[True])
    fresh = Conversation.query.filter_by(slug='another-round').one()
    assert fresh.id != conversation.id and fresh.access_policy == 'invite_only'
    assert fresh.recommended_quantities == {'tier': 'simple', 'argument_target': 4}
    assert fresh.short_title == 'Brief' and fresh.language == 'nl'
    assert AuditEvent.query.filter_by(operation='conversation.import').count() == 1


def test_import_validates_before_writing_and_never_targets_existing_polis(admin_client):
    url = '/api/v1/admin/conversations'
    for invalid in ({'version': True}, {'version': 2}, {'votes': []}, {'recommendationTier': {}},
                    {'seedStatements': [{'text': 'x', 'meta': False, 'pid': 9}]},
                    {'seedStatements': [{'text': ' ', 'meta': False}]},
                    {'seedStatements': [{'text': 'x', 'meta': True}] * 2}):
        body = _creation_body(**_template())
        body['round'].update(invalid)
        assert admin_client.post(url, json=body).status_code == 400
    with patch('app.PolisServerClient.add_seeds_each') as add:
        assert admin_client.post(url, json=_creation_body(**_template())).status_code == 400
        add.assert_not_called()
    assert Conversation.query.filter_by(slug='new-catalog-conversation').count() == 0


def test_seed_failure_has_one_receipt_and_does_not_repeat_creation(app, admin_client):
    _managed(app)
    with patch('app.PolisServerClient.create_conversation', return_value='fresh-vote') as create, \
            patch('app.PolisServerClient.add_seeds_each', side_effect=PolisServerError('private')):
        result = admin_client.post('/api/v1/admin/conversations', json=_creation_body(**_template()))
    assert result.status_code == 201
    create.assert_called_once()
    assert result.get_json()['data']['importedSeeds'] == {'copied': 0, 'failed': 1}
    assert 'private' not in result.text


def test_unverifiable_seeds_are_not_silently_omitted(admin_client, conversation):
    with patch('app.PolisServerClient.get_statements', return_value=None):
        response = admin_client.get(f'/api/v1/admin/conversations/{conversation.id}/configuration')
    assert response.status_code == 503


def test_export_never_truncates_more_seeds_than_a_new_round_can_accept(admin_client, conversation):
    seeds = [{'tid': index, 'txt': f'Seed {index}', 'is_seed': True} for index in range(201)]
    with patch('app.PolisServerClient.get_statements', return_value=([], seeds, [])):
        response = admin_client.get(f'/api/v1/admin/conversations/{conversation.id}/configuration')
    assert response.status_code == 422
    assert 'Seed 200' not in response.text
