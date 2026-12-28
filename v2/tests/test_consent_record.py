"""#517: a join records when the participant ticked consent, and to which wording.

The join page's tick grants an irrevocable CC0 licence, so the participation keeps
``consent_at`` and ``consent_version`` ('<message key>@<first 8 hex of the sha256 of the
English text>'). Rows from before the change stay NULL (no backfill) until the
participant ticks: in the conversation, or on a replayed join (#659).
"""

import hashlib
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

import i18n
from db import Participant, Participation, VoucherBatch, VoucherCode, db
from services.participations import (
    CONSENT_MESSAGE_KEY, ConsentRequired, consent_version, join_conversation,
)
from services.vouchers import voucher_code_hmac

JOIN_URL = '/api/v1/conversations/test-conv/participation'
MIGRATION_PATH = (
    Path(__file__).parents[1] / 'migrations' / 'versions'
    / 'd0e1f2a3b4c5_add_participation_consent_record.py'
)


def _expected_version(text: str) -> str:
    return f'accept-consent@{hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]}'


def _naive_utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ── Model ─────────────────────────────────────────────────────────────────────


def test_participation_has_nullable_consent_columns(app, participant, conversation):
    columns = Participation.__table__.c
    assert columns.consent_at.nullable is True
    assert columns.consent_version.nullable is True

    row = Participation(participant_id=participant.id, conversation_id=conversation.id,
                        pseudonym='plain-otter')
    db.session.add(row)
    db.session.commit()
    db.session.refresh(row)
    assert row.consent_at is None, 'a row made without a consent record must stay NULL'
    assert row.consent_version is None


# ── Version string ────────────────────────────────────────────────────────────


def test_consent_version_hashes_the_english_consent_text(app):
    english = i18n.resolve('accept-consent', 'en')
    assert CONSENT_MESSAGE_KEY == 'accept-consent'
    assert consent_version() == _expected_version(english)


def test_consent_version_changes_when_the_english_text_changes(app, monkeypatch):
    before = consent_version()
    monkeypatch.setitem(i18n._MESSAGES['en'], 'accept-consent',
                        i18n._MESSAGES['en']['accept-consent'] + ' Changed.')
    after = consent_version()
    assert after != before
    assert after.startswith('accept-consent@')


# ── Join through the real route ───────────────────────────────────────────────


def test_join_with_consent_records_time_and_version(auth_client, conversation):
    started = _naive_utc_now()
    response = auth_client.post(JOIN_URL, json={'pseudonym': 'consent-otter', 'consent': True})
    assert response.status_code == 201, response.get_data(as_text=True)

    row = Participation.query.filter_by(pseudonym='consent-otter').one()
    assert row.consent_at is not None, '#517: the join must record when consent was given'
    assert started <= row.consent_at.replace(tzinfo=None) <= _naive_utc_now()
    assert row.consent_version == _expected_version(i18n.resolve('accept-consent', 'en'))


def _version_of(key: str) -> str:
    text = i18n.resolve(key, 'en')
    return f'{key}@{hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]}'


def test_a_wikimedia_account_join_records_the_key_it_is_shown(auth_client, conversation):
    """#454b: a Wikimedia account ticks accept-consent, so its row names that key."""
    response = auth_client.post(JOIN_URL, json={'pseudonym': 'wiki-otter', 'consent': True})
    assert response.status_code == 201, response.get_data(as_text=True)

    row = Participation.query.filter_by(pseudonym='wiki-otter').one()
    assert row.consent_version == _version_of('accept-consent')


def test_a_code_account_join_records_the_key_it_is_shown(app, client, conversation):
    """#454b: a code (voucher) account ticks accept-consent-voucher, which has no Wikimedia
    username clause, so its row names that key and not accept-consent."""
    conversation.gated = True
    conversation.gating_type = 'voucher'
    batch = VoucherBatch(conversation_id=conversation.id)
    db.session.add(batch)
    db.session.flush()
    code = 'X7F3K9M2ABCD'
    db.session.add(VoucherCode(batch_id=batch.id, code_hmac=voucher_code_hmac(code, conversation.id)))
    db.session.commit()
    redeemed = client.post(f'/api/v1/conversations/{conversation.slug}/access-code',
                           json={'code': code})
    assert redeemed.status_code == 200, redeemed.get_data(as_text=True)

    response = client.post(JOIN_URL, json={'pseudonym': 'code-otter', 'consent': True})
    assert response.status_code == 201, response.get_data(as_text=True)

    row = Participation.query.filter_by(pseudonym='code-otter').one()
    assert row.participant.account_kind == 'voucher'
    assert row.consent_version == _version_of('accept-consent-voucher')
    assert row.consent_version != _version_of('accept-consent')


def test_join_records_the_wording_in_force_at_the_time(auth_client, conversation, monkeypatch):
    changed = 'A different consent wording for this test.'
    monkeypatch.setitem(i18n._MESSAGES['en'], 'accept-consent', changed)
    response = auth_client.post(JOIN_URL, json={'pseudonym': 'later-otter', 'consent': True})
    assert response.status_code == 201, response.get_data(as_text=True)

    row = Participation.query.filter_by(pseudonym='later-otter').one()
    assert row.consent_version == _expected_version(changed)


def test_replay_records_the_tick_on_a_row_without_one(auth_client, participant, conversation):
    """A row from before #517 records the tick a replayed join carries (#659).

    Catches the replay dropping the tick: the participant ticked the join page, yet the
    row stayed NULL and the conversation asked for the tick again.
    """
    old = Participation(participant_id=participant.id, conversation_id=conversation.id,
                        pseudonym='older-otter')
    db.session.add(old)
    db.session.commit()

    before = _naive_utc_now()
    response = auth_client.post(JOIN_URL, json={'pseudonym': 'older-otter', 'consent': True})
    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.refresh(old)
    assert old.consent_at is not None
    assert old.consent_at.replace(tzinfo=None) >= before
    assert old.consent_version == consent_version()


def test_replay_keeps_a_recorded_consent(auth_client, participant, conversation):
    """A replay never overwrites the consent a row already records."""
    given = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    old = Participation(participant_id=participant.id, conversation_id=conversation.id,
                        pseudonym='older-otter', consent_at=given,
                        consent_version='accept-consent@00000000')
    db.session.add(old)
    db.session.commit()

    response = auth_client.post(JOIN_URL, json={'pseudonym': 'older-otter', 'consent': True})
    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.refresh(old)
    assert old.consent_at.replace(tzinfo=None) == given.replace(tzinfo=None)
    assert old.consent_version == 'accept-consent@00000000'


# ── Service contract ──────────────────────────────────────────────────────────


@pytest.mark.parametrize('value', [False, None, 'true', 1])
def test_join_conversation_refuses_without_the_tick(app, participant, conversation, value):
    with pytest.raises(ConsentRequired):
        join_conversation(
            conversation=conversation, participant=participant, pseudonym='quiet-otter',
            notify_email=False, notify_talk_page=False, emailable=False,
            check_eligibility=lambda c, p: (True, 'not_required', {}),
            joining_open=True, consent=value,
        )
    assert Participation.query.count() == 0


def test_join_conversation_requires_the_consent_argument(app, participant, conversation):
    with pytest.raises(TypeError):
        join_conversation(  # Intentionally omit the required consent argument.
            conversation=conversation, participant=participant, pseudonym='quiet-otter',
            notify_email=False, notify_talk_page=False, emailable=False,
            check_eligibility=lambda c, p: (True, 'not_required', {}),
            joining_open=True,
        )


# ── Migration up/down ─────────────────────────────────────────────────────────


def _migration_module():
    spec = spec_from_file_location('consent_record_migration', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_adds_nullable_columns_without_backfill_and_downgrades():
    migration = _migration_module()
    assert migration.down_revision == 'c9d0e1f2a3b4'

    metadata = sa.MetaData()
    sa.Table(
        'participations', metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('pseudonym', sa.String(80), nullable=False),
        sa.Column('accepted_at', sa.DateTime, nullable=False),
    )
    engine = sa.create_engine('sqlite://')
    metadata.create_all(engine)

    with engine.begin() as connection:
        connection.execute(sa.text(
            "INSERT INTO participations (id, pseudonym, accepted_at) "
            "VALUES (1, 'early-otter', :at)"
        ), {'at': datetime(2026, 1, 2, 3, 4, 5)})

        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        columns = {c['name']: c for c in sa.inspect(connection).get_columns('participations')}
        assert columns['consent_at']['nullable'] is True
        assert columns['consent_version']['nullable'] is True
        row = connection.execute(sa.text(
            'SELECT consent_at, consent_version FROM participations WHERE id = 1'
        )).one()
        assert tuple(row) == (None, None), 'existing rows must stay NULL (no backfill)'

        migration.downgrade()
        names = {c['name'] for c in sa.inspect(connection).get_columns('participations')}
        assert 'consent_at' not in names
        assert 'consent_version' not in names
        assert connection.execute(sa.text(
            'SELECT pseudonym FROM participations WHERE id = 1'
        )).scalar() == 'early-otter'
