"""Optional feature choices (#677) belong to the current account alone."""
from importlib import import_module

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import g

from db import ACCOUNT_KIND_VOUCHER, AuditEvent, FeaturePreference, Participant, db
from services.feature_preferences import DEFAULTS
from tests.conftest import login

URL = '/api/v1/feature-preferences'
OFF = {'feature': 'writingTips', 'enabled': False}


def _assert_preferences(response, choice, *, grouped=None):
    choices = {'writingTips': choice, 'groupRewordings': grouped}
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Cookie' in response.vary
    assert response.get_json() == {'data': {
        key: {'default': default, 'choice': choices.get(key)}
        for key, default in DEFAULTS.items()
    }}


def test_features_are_independent_and_only_explicit_choices_are_stored(auth_client):
    preferences = auth_client.get(URL).get_json()['data']
    features = {'statementChecks', 'nextStatementTip', 'rewordTip', 'proposeTip', 'argumentsTip', 'reportTip'}
    assert all(preferences[key] == {'default': True, 'choice': None} for key in features)
    assert FeaturePreference.query.count() == 0
    for feature in features:
        response = auth_client.put(URL, json={'feature': feature, 'enabled': False})
        assert response.status_code == 200
        preferences[feature]['choice'] = False
        assert response.get_json()['data'] == preferences
    assert FeaturePreference.query.count() == len(features)
    auth_client.put(URL, json={'feature': 'rewordTip', 'enabled': True})
    preferences['rewordTip']['choice'] = True
    assert auth_client.get(URL).get_json()['data'] == preferences
    assert AuditEvent.query.count() == 0


def test_choices_follow_the_account_across_sessions(app, auth_client, participant, admin_participant):
    # No consultation or participation is needed. Reading defaults creates no row.
    _assert_preferences(auth_client.get(URL), None)
    assert FeaturePreference.query.count() == 0
    for _ in range(2):
        _assert_preferences(auth_client.put(URL, json=OFF), False)

    # The fixture's app context outlives each request. Clear its cached participant
    # when moving to another browser.
    other = app.test_client()
    g.pop('participant', None)
    login(other, admin_participant.mw_username)
    _assert_preferences(other.get(URL, query_string={'participant_id': participant.id}), None)
    g.pop('participant', None)
    login(other, participant.mw_username)
    _assert_preferences(other.get(URL), False)
    _assert_preferences(other.put(URL, json={**OFF, 'enabled': True}), True)
    _assert_preferences(auth_client.get(URL), True)
    assert FeaturePreference.query.one().participant_id == participant.id
    assert AuditEvent.query.count() == 0


def test_access_codes_keep_distinct_choices_even_in_the_same_consultation(client, conversation):
    for index in (1, 2):
        account = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=conversation.id,
                              xid=str(index) * 64)
        db.session.add(account)
        db.session.commit()
        g.pop('participant', None)
        with client.session_transaction() as session:
            session['xid'] = account.xid
        _assert_preferences(client.get(URL), None)
        _assert_preferences(client.put(URL, json=OFF), False)
        _assert_preferences(client.get(URL), False)
    assert FeaturePreference.query.count() == 2


@pytest.mark.parametrize('bad', [
    {}, [], {'enabled': False}, {'feature': 'writingTips'}, {**OFF, 'participant_id': 2},
    {**OFF, 'feature': 'unknown'}, {**OFF, 'feature': []},
    {**OFF, 'enabled': 'false'}, {**OFF, 'enabled': 0}, {**OFF, 'enabled': None},
])
def test_invalid_preferences_cannot_be_stored(auth_client, bad):
    response = auth_client.put(URL, json=bad)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'validation_failed'
    assert FeaturePreference.query.count() == 0


def test_write_requires_the_session_csrf_token(app, auth_client):
    app.config['WTF_CSRF_ENABLED'] = True
    response = auth_client.put(URL, json=OFF)
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'csrf_failed'
    assert FeaturePreference.query.count() == 0
    token = auth_client.get('/api/v1/session').get_json()['data']['csrfToken']
    _assert_preferences(auth_client.put(URL, json=OFF, headers={'X-CSRFToken': token}), False)


def test_openapi_lists_exactly_the_supported_features(client):
    schemas = client.get('/api/v1/openapi.json').get_json()['components']['schemas']
    feature = schemas['FeaturePreferenceRequest']['properties']['feature']
    data = schemas['FeaturePreferencesResponse']['properties']['data']
    assert set(feature['enum']) == data['properties'].keys() == set(data['required']) == DEFAULTS.keys()


def test_migration_adds_only_account_preferences_and_cascades_on_deletion():
    migration = import_module('migrations.versions.ab677fe19a0d_feature_preferences')
    with sa.create_engine('sqlite://').begin() as connection:
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        connection.exec_driver_sql('CREATE TABLE participants (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('INSERT INTO participants VALUES (1), (2)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            preferences = FeaturePreference.__table__
            assert connection.execute(sa.select(preferences)).all() == []
            connection.execute(preferences.insert().values(participant_id=1, **OFF))
            connection.exec_driver_sql('DELETE FROM participants WHERE id = 1')
            assert connection.execute(sa.select(preferences)).all() == []
            migration.downgrade()
            assert sa.inspect(connection).get_table_names() == ['participants']
            assert connection.exec_driver_sql('SELECT id FROM participants').scalar_one() == 2


def test_order_audit_records_only_changes_and_follows_account(app, auth_client, participant):
    _assert_preferences(auth_client.put(URL, json=OFF), False)
    for enabled in (False, True, True):
        response = auth_client.put(URL, json={'feature': 'groupRewordings', 'enabled': enabled})
        assert response.get_json()['data']['groupRewordings']['choice'] is enabled
    other = app.test_client()
    g.pop('participant', None)
    login(other, participant.mw_username)
    _assert_preferences(other.get(URL), False, grouped=True)
    assert other.put(URL, json={'feature': 'groupRewordings', 'enabled': False}).status_code == 200
    history = AuditEvent.query.order_by(AuditEvent.id).all()
    assert [row.detail for row in history] == [{'mode': 'family'}, {'mode': 'mixed'}]
    for row in history:
        assert row.operation == 'explore.family_order'
        assert row.actor_participant_id == participant.id and row.ts
        assert row.conversation_id is None and row.target_id is None
