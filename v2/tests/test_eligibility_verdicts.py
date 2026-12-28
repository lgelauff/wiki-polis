"""Stored canivote verdicts (#406 part a): reuse, failures, retention, privacy, migration."""

import ast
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
                                    active=True, eligibility_event_id=POLICY,
                                    access_policy='invite_only', gated=True,
                                    gating_type='wiki_based'))
    db.session.commit()
    login(client, participant.mw_username)

    with patch(UPSTREAM, return_value=_answer('eligible')) as upstream:
        for slug, pseudonym in (('first', 'calm-otter'), ('second', 'brave-heron')):
            resp = client.post(f'/api/v1/conversations/{slug}/participation',
                               json={'consent': True, 'pseudonym': pseudonym})
            assert resp.status_code == 201, resp.get_data(as_text=True)

    upstream.assert_called_once()
    parts = Participation.query.filter_by(participant_id=participant.id).all()
    assert len(parts) == 2
    assert EligibilityVerdict.query.count() == 1
    # The deprecated join-time copy stays empty on new rows.
    for part in parts:
        assert (part.eligibility_status, part.eligibility_checked_at,
                part.eligibility_detail) == (None, None, None)


# ── Deprecated participations.eligibility_* columns ─────────────────────────

DEPRECATED_COLUMNS = {'eligibility_status', 'eligibility_checked_at', 'eligibility_detail'}
V2 = Path(__file__).parents[1]


def _deprecated_column_uses(path):
    """Attribute access, keyword argument or string literal naming a deprecated column."""
    uses = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        name = None
        if isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, ast.keyword):
            name = node.arg
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            name = next((c for c in DEPRECATED_COLUMNS if c in node.value), None)
        if name in DEPRECATED_COLUMNS:
            uses.append(f'{path.relative_to(V2)}:{node.lineno} {name}')
    return uses


def test_no_application_code_reads_or_writes_the_deprecated_columns():
    """Only the model declares them (#406); everything else uses eligibility_verdicts."""
    skip = {'tests', 'migrations', 'frontend', 'node_modules', '.venv'}
    uses = []
    for path in sorted(V2.rglob('*.py')):
        if skip & set(path.relative_to(V2).parts) or path == V2 / 'db.py':
            continue
        uses += _deprecated_column_uses(path)
    assert uses == []


# ── Migration e2f3a4b5c6d7 ───────────────────────────────────────────────────

MIGRATION_PATH = (Path(__file__).parents[1] / 'migrations' / 'versions'
                  / 'e2f3a4b5c6d7_store_eligibility_verdicts.py')


def _migration():
    spec = spec_from_file_location('eligibility_verdicts_migration', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_adds_verdicts_keeps_deprecated_columns_and_downgrades():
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
    participations_columns = {'id', 'participant_id', 'pseudonym', *DEPRECATED_COLUMNS}

    with engine.begin() as connection:
        connection.execute(sa.text("INSERT INTO participants (id) VALUES (1)"))
        connection.execute(sa.text(
            "INSERT INTO participations (id, participant_id, pseudonym, eligibility_status) "
            "VALUES (1, 1, 'calm-otter', 'eligible')"))
        migration.op = Operations(MigrationContext.configure(connection))

        migration.upgrade()
        inspector = sa.inspect(connection)
        columns = {c['name']: c for c in inspector.get_columns('participations')}
        assert set(columns) == participations_columns
        assert all(columns[name]['nullable'] for name in DEPRECATED_COLUMNS)
        assert {c['name'] for c in inspector.get_columns('eligibility_verdicts')} == {
            'id', 'participant_id', 'policy_id', 'verdict', 'failed_rules',
            'unmeasured_rules', 'checked_at', 'attempted_at', 'retry_at',
        }
        # Old values survive; a new row may leave the deprecated columns empty.
        assert connection.execute(sa.text(
            "SELECT pseudonym, eligibility_status FROM participations")).one() == (
            'calm-otter', 'eligible')
        connection.execute(sa.text(
            "INSERT INTO participations (id, participant_id, pseudonym) "
            "VALUES (2, 1, 'brave-heron')"))

        migration.downgrade()
        inspector = sa.inspect(connection)
        assert 'eligibility_verdicts' not in inspector.get_table_names()
        assert {c['name'] for c in inspector.get_columns('participations')} == (
            participations_columns)
        assert connection.execute(sa.text(
            "SELECT eligibility_status FROM participations WHERE id = 1")).scalar() == 'eligible'


# ── One call at a time, and one shared wait (#406 part b review) ─────────────

def test_a_second_request_while_a_call_is_in_flight_makes_no_call(app, participant):
    """The claim is committed before the call, so a request that arrives meanwhile
    answers as "not due yet" instead of calling canivote too."""
    during = []

    def upstream(*args, **kwargs):
        during.append(_check(participant, NOW + timedelta(seconds=2)))
        return _answer('eligible')

    with patch(UPSTREAM, side_effect=upstream) as fake:
        first = _check(participant, NOW)
        later = [_check(participant, NOW + timedelta(seconds=s)) for s in (3, 4, 5)]

    assert fake.call_count == 1
    assert [d.status for d in during] == ['unavailable']
    assert first.allowed is True
    assert all(d.allowed for d in later)


def test_an_in_flight_recheck_keeps_a_joined_persons_last_verdict(app, participant):
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW)
    day2 = NOW + timedelta(days=1)
    during = []

    def upstream(*args, **kwargs):
        during.append(_check(participant, day2 + timedelta(seconds=1), keep_last=True))
        return _answer('eligible')

    with patch(UPSTREAM, side_effect=upstream) as fake:
        _check(participant, day2, keep_last=True)

    assert fake.call_count == 1
    assert [d.status for d in during] == ['eligible']


def test_a_claim_older_than_the_hold_is_taken_over(app, participant):
    """A request that died mid-call does not hold the account for ever."""
    db.session.add(EligibilityVerdict(
        participant_id=participant.id, policy_id=POLICY, failed_rules=[],
        unmeasured_rules=[], attempted_at=NOW.replace(tzinfo=None),
    ))
    db.session.commit()

    with patch(UPSTREAM, return_value=_answer('eligible')) as fake:
        assert _check(participant, NOW + timedelta(seconds=5)).status == 'unavailable'
        assert fake.call_count == 0
        assert _check(participant, NOW + timedelta(seconds=16)).allowed is True
        assert fake.call_count == 1


def _other(n=1):
    other = Participant(mw_user_id=7000 + n, mw_username=f'Someone{n}', xid=f'o{n}')
    db.session.add(other)
    db.session.commit()
    return other


@pytest.mark.parametrize('failure', (
    {'return_value': _answer(None, status_code=429, headers={'Retry-After': '120'})},
    {'return_value': _answer(None, status_code=503, headers={'Retry-After': '120'})},
    {'side_effect': requests.Timeout('timed out')},
), ids=('429', '503', 'timeout'))
def test_after_canivote_is_overloaded_no_account_is_called_until_the_wait_ends(
    app, participant, failure,
):
    other = _other()
    with patch(UPSTREAM, **failure):
        _check(participant, NOW)
    wait = 120 if 'return_value' in failure else 60

    with patch(UPSTREAM, return_value=_answer('eligible')) as fake:
        held = _check(other, NOW + timedelta(seconds=wait - 1))
        assert fake.call_count == 0
        assert held.status == 'unavailable'
        assert _check(other, NOW + timedelta(seconds=wait)).allowed is True
        assert fake.call_count == 1


def test_the_shared_wait_answers_a_joined_person_from_the_last_verdict(app, participant):
    other = _other()
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(other, NOW)
    with patch(UPSTREAM, return_value=_answer(None, status_code=429)):
        _check(participant, NOW + timedelta(days=1))

    with patch(UPSTREAM, return_value=_answer('not_eligible')) as fake:
        kept = _check(other, NOW + timedelta(days=1, seconds=30), keep_last=True)
    assert fake.call_count == 0
    assert kept.allowed is True


def test_a_refusal_for_one_account_does_not_hold_the_others(app, participant):
    """Only an overloaded or absent canivote starts the shared wait; an unreadable
    answer about one account does not."""
    other = _other()
    with patch(UPSTREAM, return_value=_answer('maybe')):
        _check(participant, NOW)
    with patch(UPSTREAM, return_value=_answer('eligible')) as fake:
        assert _check(other, NOW + timedelta(seconds=1)).allowed is True
    assert fake.call_count == 1


def test_ask_false_with_keep_last_answers_from_the_last_verdict(app, participant):
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW)
    with patch(UPSTREAM) as fake:
        day2 = NOW + timedelta(days=1)
        assert _check(participant, day2, ask=False, keep_last=True).allowed is True
        assert _check(participant, day2, ask=False).status == 'unavailable'
    assert fake.call_count == 0


def test_a_row_pruned_by_another_request_mid_call_is_not_an_error(app, participant):
    """Another request's prune deletes the row this one is updating (StaleDataError at
    the flush): the save gives way, and the answer still stands."""
    def upstream(*args, **kwargs):
        # The other request's DELETE, in this transaction so the ORM row goes stale.
        db.session.execute(EligibilityVerdict.__table__.delete())
        return _answer('eligible')

    with patch(UPSTREAM, side_effect=upstream):
        decision = _check(participant, NOW)

    assert decision.allowed is True


# ── R10: indeterminate after eligible, for someone who has joined ─────────────

def test_indeterminate_after_eligible_is_a_failed_recheck_for_a_joined_person(
    app, participant, caplog,
):
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW, keep_last=True)
    checked_at = _row(participant).checked_at
    day2 = NOW + timedelta(days=1)

    with patch(UPSTREAM, return_value=_answer('indeterminate')), caplog.at_level(logging.WARNING):
        kept = _check(participant, day2, keep_last=True, conversation_id=17)

    assert kept.allowed is True
    row = _row(participant)
    assert (row.verdict, row.checked_at) == ('eligible', checked_at)
    assert row.attempted_at.replace(tzinfo=timezone.utc) == day2
    assert row.retry_at.replace(tzinfo=timezone.utc) == day2 + timedelta(hours=1)
    records = [r for r in caplog.records if 'kept eligible' in r.getMessage()]
    assert [r.conversation_id for r in records] == [17]
    assert participant.mw_username not in caplog.text

    with patch(UPSTREAM, return_value=_answer('eligible')) as fake:
        assert _check(participant, day2 + timedelta(minutes=59), keep_last=True).allowed
        assert fake.call_count == 0
        assert _check(participant, day2 + timedelta(hours=1), keep_last=True).allowed
        assert fake.call_count == 1


def test_indeterminate_after_eligible_is_a_new_verdict_for_someone_not_joined(
    app, participant,
):
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW)
    with patch(UPSTREAM, return_value=_answer('indeterminate')):
        decision = _check(participant, NOW + timedelta(days=1))

    assert decision.allowed is False
    assert _row(participant).verdict == 'indeterminate'


# ── R13: a kept verdict is honoured for at most 7 days without a successful check ──

@pytest.mark.parametrize('failure', (
    {'return_value': _answer(None, status_code=502)},
    {'return_value': _answer('indeterminate')},
))
def test_a_kept_verdict_is_honoured_for_at_most_seven_days(app, participant, failure):
    """R13 (owner, 2026-12-09): for someone who has joined, a kept verdict counts for at
    most KEPT_VERDICT_CAP after the last successful check, while canivote fails, cannot
    measure a rule, or is not due; then it is "could not confirm"."""
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW, keep_last=True)

    with patch(UPSTREAM, **failure):
        kept = _check(participant, NOW + timedelta(days=6, hours=23), keep_last=True)
        assert kept.allowed is True
        assert _check(participant, NOW + timedelta(days=6, hours=23, minutes=1),
                      ask=False, keep_last=True).allowed is True
    with patch(UPSTREAM, **failure):
        late = NOW + timedelta(days=7, seconds=1)
        refused = _check(participant, late, keep_last=True)
        assert (refused.allowed, refused.status) == (False, 'unavailable')
        assert 'policy' not in refused.detail
        assert _check(participant, late, ask=False, keep_last=True).allowed is False
    assert _row(participant).verdict == 'eligible'


def test_a_successful_check_restarts_the_seven_days(app, participant):
    with patch(UPSTREAM, return_value=_answer('eligible')):
        _check(participant, NOW, keep_last=True)
        _check(participant, NOW + timedelta(days=5), keep_last=True)
    with patch(UPSTREAM, return_value=_answer(None, status_code=502)):
        assert _check(participant, NOW + timedelta(days=11), keep_last=True).allowed is True
        assert _check(participant, NOW + timedelta(days=12, seconds=1),
                      keep_last=True).allowed is False


def test_private_live_counts_exclude_cache_hits_and_do_not_mix_failures_into_rate(
        app, participant, caplog):
    from flask import g

    from logging_setup import ELIGIBILITY_CALLS, RedactingJsonFormatter
    from tools.indeterminate_checks import summarize

    next_day = NOW + timedelta(days=1)
    replies = [
        _answer('eligible'),
        _answer('indeterminate', criteria=[
            {'metric': 'age', 'passed': None}, {'metric': 'age', 'passed': None},
            {'metric': 'edits', 'passed': None},
            {'metric': 'unsafe user=Private\nraw', 'passed': None},
        ]),
        _answer(None, status_code=500, headers={'Retry-After': 'Private'}),
        _answer('not_eligible'),
    ]
    with app.test_request_context('/'), caplog.at_level(logging.INFO), patch(
            UPSTREAM, side_effect=replies) as upstream:
        g.participant = participant
        g.request_id = 'Private-id'
        assert _check(participant, NOW, conversation_id=7).allowed
        assert _check(participant, NOW, conversation_id=8).allowed  # cached
        assert _check(participant, next_day, keep_last=True, conversation_id=7).allowed
        assert _check(participant, next_day, keep_last=True, conversation_id=7).allowed  # retry wait
        later = next_day + timedelta(hours=2)
        assert not _check(participant, later, conversation_id=7).allowed
        assert not _check(participant, later, conversation_id=8).allowed  # backoff
        assert not _check(participant, later + timedelta(hours=2), conversation_id=7).allowed
        assert upstream.call_count == 4

    formatter = RedactingJsonFormatter()
    events = [formatter.format(rec) for rec in caplog.records if rec.name == ELIGIBILITY_CALLS.name]
    assert len(events) == 4
    for line in events:
        assert 'participant_id' not in line and 'Private' not in line
        assert participant.mw_username not in line
        assert 'not_eligible' not in line and 'eligible' not in line
    assert 'Private' not in caplog.text
    report = summarize(formatter.format(rec) for rec in caplog.records)
    assert report['live'] == [{
        'policy': POLICY, 'conversation_id': 7, 'attempts': 4, 'answered': 3,
        'failed': 1, 'kept_eligible': 1, 'indeterminate': 1, 'indeterminate_rate': 1 / 3,
        'metrics': {'age': 1, 'edits': 1, 'unknown': 1},
    }]
    assert report['groups'][0]['checks'] == 1
