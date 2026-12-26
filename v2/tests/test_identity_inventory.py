"""Only aggregate counts cross the CLI boundary for #96 and #570."""

from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from db import (ACCOUNT_KIND_VOUCHER, Conversation, Participant, Participation, ReminderOptIn, db)
from services.identity_inventory import identity_inventory

NOW = datetime(2026, 12, 31, 16, tzinfo=timezone.utc)


def test_cutoff_counts_shared_identities_once_and_excludes_practice_and_codes(app, participant):
    def join(name, age, person, *, practice=False):
        conv = Conversation(slug=name, title=name, polis_id=name, active=age is None,
                            access_policy='demo' if practice else 'public',
                            closed_at=None if age is None else NOW - timedelta(days=age))
        membership = Participation(participant=person, conversation=conv, pseudonym='alias-' + name)
        db.session.add(membership)
        return membership

    participant.xid_key_version = 1
    old = join('old', 181, participant)
    join('boundary', 180, participant)
    join('newer', 179, participant)
    join('open', None, participant)
    join('practice', 500, participant, practice=True)
    join('guest', 500, Participant(xid='demo', is_demo=True, xid_key_version=1))
    join('single', 500, Participant(xid='single', account_kind=ACCOUNT_KIND_VOUCHER))
    db.session.flush()
    db.session.add(ReminderOptIn(participation_id=old.id, channel='email', reminder_type='results'))
    db.session.commit()

    counts = identity_inventory(days=180, now=NOW)
    assert counts == {
        'legacy_accounts': 1, 'legacy_accounts_missing_wiki_id': 0, 'legacy_memberships': 4,
        'unknown_version_accounts': 0, 'closed_consultations_with_links': 2,
        'links_at_cutoff': 2, 'accounts_at_cutoff': 1, 'accounts_with_other_memberships': 1,
        'mail_states_on_affected_accounts': 0, 'links_before_reveal_expiry': 0,
        'links_with_public_username': 0, 'linked_recognition_grants': 0,
        'linked_command_receipts': 0, 'linked_content_flags': 0, 'linked_pass_signals': 0,
        'linked_argument_choices': 0, 'linked_argument_side_states': 0,
        'eligibility_records_on_affected_accounts': 0, 'linked_opt_ins': 1, 'linked_deliveries': 0,
    }
    assert identity_inventory(days=37, now=NOW)['links_at_cutoff'] == 3
    assert identity_inventory(days=180, now=NOW) == counts
    assert Participation.query.count() == 7
    assert ReminderOptIn.query.count() == 1
    assert participant.xid_key_version == 1


def test_retention_cli_counts_mail_rows_without_reading_notes_or_pauses(app, participant):
    from db import ReminderMailState

    conv = Conversation(slug='old', title='Old', polis_id='old', active=False,
                        access_policy='public', closed_at=NOW - timedelta(days=181))
    db.session.add_all([
        Participation(participant=participant, conversation=conv, pseudonym='alias'),
        ReminderMailState(participant_id=participant.id, note_wiki='private-wiki',
                          note_claimed_at=NOW, paused_at=NOW),
    ])
    db.session.commit()
    queries = []

    def capture_sql(conn, cursor, statement, params, context, many):
        if 'reminder_mail_states' in statement:
            queries.append(statement.lower())

    event.listen(db.engine, 'before_cursor_execute', capture_sql)
    try:
        counts = identity_inventory(days=180, now=NOW)
    finally:
        event.remove(db.engine, 'before_cursor_execute', capture_sql)
    assert counts['mail_states_on_affected_accounts'] == 1
    assert all(type(count) is int for count in counts.values())
    assert len(queries) == 1
    assert 'note_' not in queries[0] and 'paused_at' not in queries[0]


def test_cli_exposes_only_counts_and_has_no_write_mode(app):
    db.session.add_all([Participant(xid='private-token', xid_key_version=1),
                        Participant(xid='unknown-token', xid_key_version=3)])
    db.session.commit()
    run = app.test_cli_runner()
    result = run.invoke(args=['identity-inventory', '--days', '37'])
    assert result.exit_code == 0, result.output
    counts = json.loads(result.output)
    assert all(type(count) is int for count in counts.values())
    assert counts['legacy_accounts_missing_wiki_id'] == counts['unknown_version_accounts'] == 1
    assert 'token' not in result.output
    for args in ([], ['--days', '0'], ['--days', '37', '--apply']):
        assert run.invoke(args=['identity-inventory', *args]).exit_code == 2


def test_cli_never_prints_a_database_error_or_partial_counts(app):
    error = OperationalError('private database detail', {}, RuntimeError('private cause'))
    with patch('services.identity_inventory.identity_inventory', side_effect=error):
        result = app.test_cli_runner().invoke(args=['identity-inventory', '--days', '180'])
    assert result.exit_code == 1
    assert 'private' not in result.output
    assert 'No counts returned' in result.output


def test_day_37_reports_conflicts_and_only_the_matching_memberships(app, participant):
    from db import Argument, ArgumentVote, FeaturedStatement, RecognitionLink, StatementPassSignal

    participant_id = participant.id
    for day in (36, 37, 59, 60):
        name = f'round{day}'
        conv = Conversation(slug=name, title=name, polis_id=name, active=False,
                            access_policy='public', closed_at=NOW - timedelta(days=day))
        part = Participation(participant=participant, conversation=conv, pseudonym='alias-' + name,
                             public_username='Somebody' if day in (36, 37) else None)
        card = FeaturedStatement(conversation=conv, polis_statement_id=1)
        argument = Argument(featured_statement=card, body='A proposal', side='pro')
        db.session.add_all([part, ArgumentVote(argument=argument, participant_id=participant_id)])
        db.session.flush()
        db.session.add_all([
            RecognitionLink(participation_id=part.id, selection_id=card.id, token=name, preview=name),
            StatementPassSignal(participant_id=participant_id, conversation_id=conv.id,
                                statement_id=1, reason='unsure'),
        ])
    db.session.commit()
    counts = identity_inventory(days=37, now=NOW)
    assert counts['links_at_cutoff'] == 3
    assert counts['links_before_reveal_expiry'] == 2
    assert counts['links_with_public_username'] == 1
    assert counts['linked_recognition_grants'] == 3
    assert counts['linked_argument_choices'] == counts['linked_pass_signals'] == 3
    assert counts['accounts_with_other_memberships'] == 1
    assert RecognitionLink.query.count() == ArgumentVote.query.count() == 4
