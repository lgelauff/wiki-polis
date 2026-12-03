"""Stored canivote verdicts (#406 part a): reuse, failures, retention, privacy, migration."""

import json
import logging
from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from db import Conversation, EligibilityVerdict, Participant, Participation, db
from services.eligibility import check_eligibility
from tests.conftest import login

BASE = 'https://canivote.example'
POLICY = 'policy-123'
UPSTREAM = 'services.eligibility.requests.get'
# 10:00 UTC, so an hour later is still the same UTC day.
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)


def _answer(verdict, status_code=200, headers=None, criteria=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = {
        'verdict': verdict,
        'user': 'TestUser',
        'policy': POLICY,
        'reason': 'Fails 1 of 3 rules.',
        'criteria': criteria if criteria is not None else [
            {'metric': 'is_blocked', 'passed': True, 'scope': 'nlwiki',
             'required': {'value': False, 'display': 'not blocked'},
             'observed': {'value': False, 'display': 'not blocked'}},
            {'metric': 'edit_count', 'passed': False, 'scope': 'nlwiki',
             'required': {'value': 500, 'display': '500 edits'},
             'observed': {'value': 21, 'display': '21 edits'}},
            {'metric': 'registration_age', 'passed': None, 'scope': 'nlwiki',
             'required': {'value': 30, 'display': '30 days'}, 'observed': None},
        ],
    }
    return resp


def _check(participant, now, **kw):
    return check_eligibility(participant, POLICY, base_url=BASE, user_agent='test', now=now, **kw)


def _row(participant):
    return EligibilityVerdict.query.filter_by(
        participant_id=participant.id, policy_id=POLICY).one()


def test_verdict_stores_rules_by_position_and_metric_only(app, participant, caplog):
    with patch(UPSTREAM, return_value=_answer('not_eligible')), caplog.at_level(logging.DEBUG):
        decision = _check(participant, NOW)

    assert (decision.allowed, decision.status) == (False, 'ineligible')
    row = _row(participant)
    assert row.verdict == 'not_eligible'
    assert row.failed_rules == [{'index': 1, 'metric': 'edit_count'}]
    assert row.unmeasured_rules == [{'index': 2, 'metric': 'registration_age'}]
    # No username, observed value or canivote prose in the row or the log.
    stored = json.dumps({c.name: str(getattr(row, c.name)) for c in row.__table__.columns})
    for leak in (participant.mw_username, '21 edits', 'Fails 1 of 3'):
        assert leak not in stored
        assert leak not in caplog.text


def test_no_such_account_is_not_eligible_with_no_rules(app, participant):
    with patch(UPSTREAM, return_value=_answer('not_eligible', criteria=[])):
        decision = _check(participant, NOW)

    assert (decision.allowed, decision.status) == (False, 'ineligible')
    row = _row(participant)
    assert (row.verdict, row.failed_rules, row.unmeasured_rules) == ('not_eligible', [], [])


def test_eligible_is_reused_until_the_next_utc_day(app, participant):
    with patch(UPSTREAM, return_value=_answer('eligible')) as upstream:
        _check(participant, NOW)
        later = _check(participant, NOW.replace(hour=23, minute=59))
        assert upstream.call_count == 1
        assert later.allowed is True
        _check(participant, datetime(2026, 12, 4, 0, 1, tzinfo=timezone.utc))
        assert upstream.call_count == 2


@pytest.mark.parametrize('verdict', ('not_eligible', 'indeterminate'))
def test_a_refusal_is_rechecked_after_an_hour(app, participant, verdict):
    with patch(UPSTREAM, return_value=_answer(verdict)) as upstream:
        _check(participant, NOW)
        again = _check(participant, NOW + timedelta(minutes=59))
        assert upstream.call_count == 1
        assert again.allowed is False
    with patch(UPSTREAM, return_value=_answer('eligible')) as upstream:
        after = _check(participant, NOW + timedelta(minutes=61))
        upstream.assert_called_once()
    assert after.allowed is True
    assert _row(participant).verdict == 'eligible'


@pytest.mark.parametrize('failure', (
    {'return_value': _answer(None, status_code=502)},
    {'side_effect': requests.Timeout('timed out')},
    {'return_value': _answer('maybe')},
))
def test_a_failed_call_never_overwrites_the_stored_verdict(app, participant, failure):
    with patch(UPSTREAM, return_value=_answer('not_eligible')):
        _check(participant, NOW)
    first = _row(participant)
    checked_at, failed = first.checked_at, first.failed_rules

    later = NOW + timedelta(hours=2)
    with patch(UPSTREAM, **failure):
        decision = _check(participant, later)

    assert (decision.allowed, decision.status) == (False, 'unavailable')
    row = _row(participant)
    assert row.verdict == 'not_eligible'
    assert row.checked_at == checked_at
    assert row.failed_rules == failed
    assert row.attempted_at.replace(tzinfo=timezone.utc) == later


def test_no_verdict_after_a_failure_means_not_admitted(app, participant):
    with patch(UPSTREAM, return_value=_answer(None, status_code=500)):
        decision = _check(participant, NOW)
    assert decision.allowed is False
    assert _row(participant).verdict is None


@pytest.mark.parametrize(('headers', 'wait'), (
    ({}, 60),
    ({'Retry-After': '120'}, 120),
    ({'Retry-After': '5'}, 60),
    ({'Retry-After': '86400'}, 3600),
    ({'Retry-After': 'Thu, 03 Dec 2026 10:05:00 GMT'}, 300),
    ({'Retry-After': 'soon'}, 60),
))
def test_after_a_failure_no_call_is_made_before_the_retry_time(app, participant, headers, wait):
    with patch(UPSTREAM, return_value=_answer(None, status_code=429, headers=headers)):
        _check(participant, NOW)

    with patch(UPSTREAM, return_value=_answer('eligible')) as upstream:
        early = _check(participant, NOW + timedelta(seconds=wait - 1))
        assert upstream.call_count == 0
        assert early.status == 'unavailable'
        on_time = _check(participant, NOW + timedelta(seconds=wait))
        assert upstream.call_count == 1
        assert on_time.allowed is True


def test_refused_rows_over_30_days_old_are_deleted_on_the_next_write(app, participant):
    others = []
    for n in range(4):
        other = Participant(mw_user_id=9000 + n, mw_username=f'Other{n}', xid=f'x{n}')
        db.session.add(other)
        others.append(other)
    db.session.flush()
    old, recent = NOW - timedelta(days=31), NOW - timedelta(days=29)
    for other, verdict, when in (
        (others[0], 'not_eligible', old),
        (others[1], None, old),
        (others[2], 'eligible', old),
        (others[3], 'indeterminate', recent),
    ):
        db.session.add(EligibilityVerdict(
            participant_id=other.id, policy_id=POLICY, verdict=verdict,
            failed_rules=[], unmeasured_rules=[], checked_at=when if verdict else None,
            attempted_at=when,
        ))
    db.session.commit()

    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW)

    kept = {row.participant_id for row in EligibilityVerdict.query.all()}
    assert kept == {participant.id, others[2].id, others[3].id}


def test_one_verdict_serves_every_consultation_with_the_same_policy(app, client, participant):
    app.config['ACCOUNT_ELIGIBILITY_URL'] = BASE
    for slug in ('first', 'second'):
        db.session.add(Conversation(slug=slug, polis_id=f'polis-{slug}', title=slug,
                                    active=True, eligibility_event_id=POLICY))
    db.session.commit()
    login(client, participant.mw_username)

    with patch(UPSTREAM, return_value=_answer('eligible')) as upstream:
        for slug, pseudonym in (('first', 'calm-otter'), ('second', 'brave-heron')):
            resp = client.post(f'/api/v1/conversations/{slug}/participation',
                               json={'consent': True, 'pseudonym': pseudonym})
            assert resp.status_code == 201, resp.get_data(as_text=True)

    upstream.assert_called_once()
    assert Participation.query.filter_by(participant_id=participant.id).count() == 2
    assert EligibilityVerdict.query.count() == 1


# ── Migration e2f3a4b5c6d7 ───────────────────────────────────────────────────

MIGRATION_PATH = (Path(__file__).parents[1] / 'migrations' / 'versions'
                  / 'e2f3a4b5c6d7_store_eligibility_verdicts.py')


def _migration():
    spec = spec_from_file_location('eligibility_verdicts_migration', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_adds_verdicts_drops_old_columns_and_downgrades():
    migration = _migration()
    assert migration.down_revision == 'd0e1f2a3b4c5'
    metadata = sa.MetaData()
    sa.Table('participants', metadata, sa.Column('id', sa.Integer, primary_key=True))
    sa.Table(
        'participations', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('participant_id', sa.Integer, nullable=False),
        sa.Column('pseudonym', sa.String(80), nullable=False),
        sa.Column('eligibility_status', sa.String(16), nullable=True),
        sa.Column('eligibility_checked_at', sa.DateTime, nullable=True),
        sa.Column('eligibility_detail', sa.JSON, nullable=True),
    )
    engine = sa.create_engine('sqlite://')
    metadata.create_all(engine)

    with engine.begin() as connection:
        connection.execute(sa.text("INSERT INTO participants (id) VALUES (1)"))
        connection.execute(sa.text(
            "INSERT INTO participations (id, participant_id, pseudonym, eligibility_status) "
            "VALUES (1, 1, 'calm-otter', 'eligible')"))
        migration.op = Operations(MigrationContext.configure(connection))

        migration.upgrade()
        inspector = sa.inspect(connection)
        columns = {c['name'] for c in inspector.get_columns('participations')}
        assert columns == {'id', 'participant_id', 'pseudonym'}
        assert {c['name'] for c in inspector.get_columns('eligibility_verdicts')} == {
            'id', 'participant_id', 'policy_id', 'verdict', 'failed_rules',
            'unmeasured_rules', 'checked_at', 'attempted_at', 'retry_at',
        }
        assert connection.execute(sa.text(
            "SELECT pseudonym FROM participations")).scalar() == 'calm-otter'

        migration.downgrade()
        inspector = sa.inspect(connection)
        assert 'eligibility_verdicts' not in inspector.get_table_names()
        columns = {c['name'] for c in inspector.get_columns('participations')}
        assert {'eligibility_status', 'eligibility_checked_at',
                'eligibility_detail'} <= columns
