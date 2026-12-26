"""The "unanswered items" reminder (#602).

What is guarded here: it goes only to people who have MORE statements left to answer
than the site-wide number; its text names that number and never a person's count; the
count is stored nowhere and shown to nobody; neither join tick switches it on, and a
talk-page note needs the person's own tick; an access-code account never gets it; and
someone who joined and has since lost access gets the final message and nothing else.

All data here is made up. The Polis lookup is a fake that answers from a dict.
"""

import logging
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from db import (
    ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Conversation, ConversationInvite,
    EligibilityVerdict, Participant, Participation, Reminder, ReminderDelivery,
    ReminderOptIn, db,
)
from services import reminder_settings, reminder_staff_run
from services.access import lost_access
from services.reminder_batch import DryRunSender, Outcome, run_batch
from services.reminder_messages import MessageSettings, build_email, build_talk
from services.reminders import (
    JOIN_TICK_TYPES, PHASE_CLOSING, PHASE_OPENED, REMINDER_TYPES, RESULTS, STAFF_RUN_TYPES,
    UNANSWERED, is_expired, over_unanswered_threshold, recipients, unanswered_threshold_from,
)
from tests.conftest import _xid, login

DAY = date(2026, 11, 2)
NOW = datetime(2026, 11, 2, 6, 0)
APPROVED = {'metawiki': '#582'}
N = 5
# A count that appears nowhere else in this file's data, so finding it anywhere is a leak.
TELLING = 37
_ids = iter(range(60000, 61000))


class Recording:
    def __init__(self):
        self.calls = []

    def send(self, **kw):
        self.calls.append(kw)
        return Outcome('dry_run', sent_via=kw['wiki'])


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _conversation(**fields):
    n = next(_ids)
    conv = Conversation(**{
        'slug': f'u{n}', 'polis_id': f'polis{n}', 'title': f'Consultation {n}',
        'reminder_wiki': 'metawiki', 'active': True, 'access_policy': 'public',
        'phase_submission': True,
        # Both channels: see test_reminder_channels.py.
        'reminder_channels': 'both', **fields})
    db.session.add(conv)
    db.session.commit()
    return conv


def _person(**fields):
    n = next(_ids)
    fields = {'mw_user_id': n, 'mw_username': f'Editor{n}', 'xid': _xid(n), **fields}
    person = Participant(**fields)
    db.session.add(person)
    db.session.commit()
    return person


def _join(conv, person=None, *on):
    """Join, with the reminder choices given as (channel, type) pairs: what the person
    ticked on their settings page."""
    person = person or _person()
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=f'pseudo{next(_ids)}')
    db.session.add(joined)
    db.session.flush()
    for channel, kind in on:
        db.session.add(ReminderOptIn(participation_id=joined.id, channel=channel,
                                     reminder_type=kind))
    db.session.commit()
    return joined


def _remind(conv, kind=UNANSWERED, phase='submission', day=DAY):
    reminder = Reminder(conversation_id=conv.id, reminder_type=kind,
                        phase_key='' if kind == RESULTS else phase, send_day=day)
    db.session.add(reminder)
    db.session.commit()
    return reminder


class Polis:
    """Stands in for Polis's database: statements left per participation, and the lookup
    the batch is handed, built on the real rule (``over_unanswered_threshold``)."""

    def __init__(self, left=None, *, threshold=N):
        self.left = dict(left or {})          # participation id -> statements left
        self.threshold = threshold
        self.queries = []                     # one entry per query: the subjects asked about
        self.down = False

    @staticmethod
    def _subject(participant, conversation):
        return f'subject-{participant.id}-{conversation.id}'

    def _progress(self, polis_id, subjects):
        self.queries.append(list(subjects))
        if self.down:
            return None
        by_subject = {}
        for joined in Participation.query.all():
            name = self._subject(joined.participant, joined.conversation)
            if name in subjects:
                left = self.left.get(joined.id, 0)
                by_subject[name] = {'total': left + 3, 'voted': 3, 'remaining': left}
        return by_subject

    def over(self, conversation, participations):
        return over_unanswered_threshold(
            conversation, participations, threshold=self.threshold,
            subject=self._subject, progress=self._progress)


def _run(polis, sender=None, *, now=NOW, phases=None, **kw):
    return run_batch(now.date(), now=now, active_phases=phases or (lambda c: {'submission'}),
                     sender=sender or Recording(), email_cap=20, approved=APPROVED,
                     over_threshold=polis.over if polis else None, **kw)


def _rows(reminder):
    return sorted((row.participation_id, row.channel, row.status)
                  for row in ReminderDelivery.query.filter_by(reminder_id=reminder.id))


MAIL = ('email', UNANSWERED)
TALK = ('talk', UNANSWERED)


# ── The number ────────────────────────────────────────────────────────────────

def test_at_the_number_and_below_nothing_goes_out_and_above_it_does(app):
    conv = _conversation()
    none_left, below, at, above, far_above = (_join(conv, None, MAIL) for _ in range(5))
    polis = Polis({none_left.id: 0, below.id: N - 1, at.id: N, above.id: N + 1,
                   far_above.id: TELLING})
    reminder = _remind(conv)
    sender = Recording()
    _run(polis, sender)
    assert _rows(reminder) == [(above.id, 'email', 'dry_run'), (far_above.id, 'email', 'dry_run')]
    assert sorted(call['participation'].id for call in sender.calls) == [above.id, far_above.id]


def test_the_number_is_the_configured_one(app):
    conv = _conversation()
    seven, nine = _join(conv, None, MAIL), _join(conv, None, MAIL)
    reminder = _remind(conv)
    _run(Polis({seven.id: 7, nine.id: 9}, threshold=8))
    assert _rows(reminder) == [(nine.id, 'email', 'dry_run')]


@pytest.mark.parametrize(('value', 'expected'), [
    ('', 5), ('5', 5), ('8', 8), (' 12 ', 12),
    ('4', 5), ('0', 5), ('-3', 5), ('many', 5), ('5.5', 5),
])
def test_the_configured_number_is_a_whole_number_of_five_or_more(value, expected):
    assert unanswered_threshold_from(value) == expected


def test_the_app_reads_the_number_from_its_configuration(app):
    assert app.config['REMINDERS_UNANSWERED_THRESHOLD'] == 5


def test_everyone_is_asked_about_in_one_query_when_the_reminder_is_recorded(app):
    conv = _conversation()
    people = [_join(conv, None, MAIL, TALK) for _ in range(4)]
    polis = Polis({joined.id: N for joined in people})      # nobody over: nothing is sent
    _remind(conv)
    _run(polis)
    assert len(polis.queries) == 1 and len(polis.queries[0]) == 4


def test_without_a_lookup_or_without_an_answer_nobody_gets_it(app, caplog):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    first, second = _remind(conv), _remind(conv, day=DAY + timedelta(days=1))
    _run(None)                                               # no lookup at all
    assert _rows(first) == []
    polis = Polis({joined.id: TELLING})
    polis.down = True                                        # Polis's database does not answer
    with caplog.at_level(logging.ERROR):
        _run(polis, now=NOW + timedelta(days=1))
    assert _rows(second) == []
    # It says so in the log, by consultation, never by person.
    assert [record.args for record in caplog.records
            if record.name == 'services.reminders'] == [(conv.id,)]


def test_a_person_polis_has_no_name_for_is_not_over_the_number(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    over = over_unanswered_threshold(
        conv, [joined], threshold=N, subject=lambda participant, conversation: None,
        progress=lambda polis_id, subjects: pytest.fail('nobody to ask about'))
    assert over == set()


def test_someone_who_answered_enough_since_it_was_recorded_gets_nothing(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    sender = Recording()

    answers = iter([{joined.id}, set()])                     # recorded: over; before sending: not

    def over(conversation, participations):
        return next(answers) & {p.id for p in participations}
    run_batch(DAY, now=NOW, active_phases=lambda c: {'submission'}, sender=sender,
              email_cap=20, approved=APPROVED, over_threshold=over)
    assert _rows(reminder) == [(joined.id, 'email', 'skipped_expired')]
    assert sender.calls == []


# ── When it is due ────────────────────────────────────────────────────────────

def test_it_is_due_only_while_explore_is_open():
    assert not is_expired(UNANSWERED, 'submission', {'submission'})
    assert is_expired(UNANSWERED, 'submission', {'argument_mapping'})
    assert is_expired(UNANSWERED, 'submission', {'submission', 'closed'})
    # No other phase has a count yet, so there it is never due.
    assert is_expired(UNANSWERED, 'argument_mapping', {'argument_mapping'})
    assert is_expired(UNANSWERED, 'informed_voting', {'informed_voting'})
    with pytest.raises(ValueError):
        is_expired(UNANSWERED, '', {'submission'})


def test_an_expired_one_is_recorded_without_asking_about_anyone(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    polis = Polis({joined.id: TELLING})
    reminder = _remind(conv)
    _run(polis, phases=lambda c: {'argument_mapping'})
    assert polis.queries == []
    # Recorded for everyone who asked for it, and unlinked from them at once.
    assert [(row.participation_id, row.channel, row.status) for row in reminder.deliveries] == [
        (None, 'email', 'skipped_expired')]


# ── The text ──────────────────────────────────────────────────────────────────

def _texts(sender, threshold=N):
    settings = MessageSettings(base_url='https://proto.example', unanswered_threshold=threshold)
    for call in sender.calls:
        build = build_email if call['channel'] == 'email' else build_talk
        message = build(call['reminders'], settings)
        yield call['channel'], message.subject + '\n' + message.body + '\n' + message.summary


@pytest.mark.parametrize('named', [True, False])
def test_the_text_names_the_number_and_never_the_persons_count(app, named):
    conv = _conversation(reminder_talk_names_consultation=named, slug='library-hours',
                         title='Library hours')
    joined = _join(conv, None, MAIL, TALK)
    _remind(conv)
    sender = Recording()
    _run(Polis({joined.id: TELLING}), sender)
    texts = dict(_texts(sender))
    assert set(texts) == {'email', 'talk'}
    for text in texts.values():
        assert str(N) in text and str(TELLING) not in text
        assert '⧼' not in text and '$' not in text
    # The sender is handed the person and the reminders, and nothing else.
    assert all(set(call) == {'channel', 'wiki', 'participation', 'reminders'}
               for call in sender.calls)


def test_the_text_follows_the_configured_number(app):
    conv = _conversation(reminder_talk_names_consultation=False, slug='library-hours',
                         title='Library hours')
    joined = _join(conv, None, MAIL, TALK)
    _remind(conv)
    sender = Recording()
    _run(Polis({joined.id: TELLING}, threshold=8), sender)
    texts = dict(_texts(sender, threshold=8))
    assert set(texts) == {'email', 'talk'}
    for text in texts.values():
        assert '8' in text and str(TELLING) not in text


# ── The count is stored nowhere and shown to nobody ──────────────────────────

def _values(model):
    """Every stored value of a table, except its timestamps (the clock is not the count)."""
    for row in model.query.all():
        for column in model.__table__.columns:
            value = getattr(row, column.name)
            if not isinstance(value, (datetime, date)):
                yield column.name, value


def _assert_no_count(values):
    for name, value in values:
        assert value != TELLING, name
        assert str(TELLING) not in str(value), (name, value)


def test_the_count_reaches_no_row_no_log_line_and_no_result(app, caplog):
    conv = _conversation()
    joined = _join(conv, None, MAIL, TALK)
    quiet = _join(conv, None, MAIL, TALK)
    _remind(conv)
    with caplog.at_level(logging.DEBUG):
        result = _run(Polis({joined.id: TELLING, quiet.id: 2}), DryRunSender())
    assert result.totals == {('email', 'dry_run'): 1, ('talk', 'dry_run'): 1}
    for model in (Reminder, ReminderDelivery, ReminderOptIn, AuditEvent):
        _assert_no_count(_values(model))
    # The delivery table has no column a count could sit in.
    assert {column.name for column in ReminderDelivery.__table__.columns} == {
        'id', 'reminder_id', 'participation_id', 'channel', 'status', 'reason',
        'error_code', 'sent_via', 'claimed_at', 'attempted_at'}
    assert all(str(TELLING) not in record.getMessage() for record in caplog.records)
    assert str(TELLING) not in repr(result)


def test_the_rows_are_unlinked_from_the_person_from_the_next_day_on(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    _run(polis, DryRunSender())
    # The same day: still linked, for the daily cap and the one-message-a-day rule.
    later = _run(polis, DryRunSender(), now=NOW + timedelta(hours=3))
    assert _rows(reminder) == [(joined.id, 'email', 'dry_run')] and later.unlinked == 0
    # The next day's run: who it was for is gone; that one went out is kept.
    next_day = _run(polis, DryRunSender(), now=NOW + timedelta(days=1))
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    assert next_day.unlinked == 1
    assert (row.participation_id, row.claimed_at, row.attempted_at, row.sent_via) == (
        None, None, None, None)
    assert (row.channel, row.status) == ('email', 'dry_run')
    # And it is not recorded a second time.
    _run(polis, DryRunSender(), now=NOW + timedelta(days=1, hours=1))
    assert ReminderDelivery.query.filter_by(reminder_id=reminder.id).count() == 1


def _record_only(conv, polis, *, approved=APPROVED, **kw):
    """A run that is paused right after recording: the rows wait, unclaimed."""
    paused = iter([False, True])
    return run_batch(DAY, now=NOW, active_phases=lambda c: {'submission'}, sender=Recording(),
                     email_cap=20, approved=approved, paused=lambda: next(paused),
                     over_threshold=polis.over, **kw)


def _failing(**kw):
    return Outcome('failed', reason='api_error', error_code='some-wiki-code', sent_via=kw['wiki'])


def _failed(conv, joined, polis):
    sender = Recording()
    sender.send = _failing
    _run(polis, sender)


def _opted_out_before_sending(conv, joined, polis):
    _record_only(conv, polis)
    ReminderOptIn.query.filter_by(participation_id=joined.id).delete()
    db.session.commit()
    _run(polis)


def _answered_before_sending(conv, joined, polis):
    _record_only(conv, polis)
    polis.left[joined.id] = 0
    _run(polis)


def _over_the_daily_cap(conv, joined, polis):
    run_batch(DAY, now=NOW, active_phases=lambda c: {'submission'}, sender=Recording(),
              email_cap=0, approved=APPROVED, over_threshold=polis.over)


@pytest.mark.parametrize(('happened', 'status'), [
    (_failed, 'failed'),
    (_opted_out_before_sending, 'skipped_optout'),
    (_answered_before_sending, 'skipped_expired'),
    (_over_the_daily_cap, 'not_sent_limit'),
])
def test_a_row_is_unlinked_the_next_day_whatever_became_of_it(app, happened, status):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    happened(conv, joined, polis)
    assert _rows(reminder) == [(joined.id, 'email', status)]      # that day: still linked
    result = _run(polis, now=NOW + timedelta(days=1))
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    assert result.unlinked == 1
    assert (row.participation_id, row.claimed_at, row.attempted_at, row.error_code,
            row.sent_via) == (None, None, None, None, None)
    assert row.status == status


def test_a_row_left_waiting_is_settled_and_unlinked_by_the_next_days_run(app):
    """A super admin's run on a wiki where the bot is not approved, paused mid-run:
    nothing else would ever expire its waiting rows."""
    conv = _conversation(reminder_wiki='nlwiki')
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    _record_only(conv, polis, reminder_id=reminder.id, triggered_by_id=joined.participant_id)
    assert _rows(reminder) == [(joined.id, 'email', 'pending')]
    # Later the same day it still waits: a super admin can still trigger it.
    same_day = _run(polis, now=NOW + timedelta(hours=5))
    assert _rows(reminder) == [(joined.id, 'email', 'pending')] and same_day.unlinked == 0
    sender = Recording()
    next_day = _run(polis, sender, now=NOW + timedelta(days=1))
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    assert (row.participation_id, row.status) == (None, 'skipped_expired')
    assert next_day.unlinked == 1 and sender.calls == []


def test_a_claim_with_no_outcome_is_left_to_the_stale_claim_rule_and_then_unlinked(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    _record_only(conv, polis)
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    row.claimed_at = NOW                                     # a run died while sending it
    db.session.commit()
    # Ten minutes later the claim is not stale yet: nothing touches the row.
    _run(polis, now=NOW + timedelta(minutes=10))
    db.session.refresh(row)
    assert (row.participation_id, row.status, row.claimed_at) == (joined.id, 'pending', NOW)
    # The next day's run settles it as "outcome unknown" and unlinks it.
    sender = Recording()
    result = _run(polis, sender, now=NOW + timedelta(days=1))
    db.session.refresh(row)
    assert (row.participation_id, row.status, row.reason) == (None, 'failed', 'outcome_unknown')
    assert result.stale_claims == 1 and result.unlinked == 1 and sender.calls == []


def test_a_stale_claim_settled_the_same_day_is_unlinked_by_the_next_days_run(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    _record_only(conv, polis)
    row = ReminderDelivery.query.filter_by(reminder_id=reminder.id).one()
    row.claimed_at = NOW
    db.session.commit()
    _run(polis, now=NOW + timedelta(hours=2))                # settled, the same day
    db.session.refresh(row)
    assert (row.participation_id, row.status) == (joined.id, 'failed')
    _run(polis, now=NOW + timedelta(days=1))
    db.session.refresh(row)
    assert (row.participation_id, row.status, row.reason) == (None, 'failed', 'outcome_unknown')


def test_a_paused_run_unlinks_too(app):
    conv = _conversation()
    joined = _join(conv, None, MAIL)
    reminder = _remind(conv)
    polis = Polis({joined.id: TELLING})
    _run(polis, DryRunSender())
    waiting_conv = _conversation(reminder_wiki='nlwiki')
    waiting = _join(waiting_conv, None, MAIL)
    polis.left[waiting.id] = TELLING
    left_waiting = _remind(waiting_conv)
    _record_only(waiting_conv, polis, reminder_id=left_waiting.id,
                 triggered_by_id=waiting.participant_id)
    assert _rows(reminder) == [(joined.id, 'email', 'dry_run')]
    assert _rows(left_waiting) == [(waiting.id, 'email', 'pending')]
    sender = Recording()
    result = _run(polis, sender, now=NOW + timedelta(days=1), paused=True)
    assert result.paused and sender.calls == [] and result.unlinked == 2
    assert [(row.participation_id, row.status) for row in ReminderDelivery.query.order_by(
        ReminderDelivery.id)] == [(None, 'dry_run'), (None, 'skipped_expired')]


# ── The staff run must not give a row away ───────────────────────────────────

@pytest.mark.parametrize(('staff_run', 'outcome'), [(True, 'dry_run'), (False, 'not_sent_limit')])
def test_only_a_staff_run_leaves_this_reminder_out_of_the_one_message_a_day_rule(
        app, staff_run, outcome):
    """The staff run's result is shown by username: "held back: daily limit" for someone
    with no other message that day would say they got this reminder. A run that reaches
    participants still counts it, so nobody gets two messages a day from those."""
    conv = _conversation()
    joined = _join(conv, None, MAIL, ('email', PHASE_OPENED))
    polis = Polis({joined.id: TELLING})
    morning = _remind(conv)
    _run(polis, DryRunSender())
    assert _rows(morning) == [(joined.id, 'email', 'dry_run')]
    later = _remind(conv, PHASE_OPENED)
    if staff_run:
        _run(polis, DryRunSender(), now=NOW + timedelta(hours=3), reminder_id=later.id,
             triggered_by_id=joined.participant_id,
             audience=lambda c: {joined.participant_id})
    else:
        _run(polis, DryRunSender(), now=NOW + timedelta(hours=3))
    assert _rows(later) == [(joined.id, 'email', outcome)]


def test_a_staff_run_still_counts_every_other_message_of_the_day(app):
    conv = _conversation()
    joined = _join(conv, None, ('email', PHASE_OPENED), ('email', PHASE_CLOSING))
    _remind(conv, PHASE_OPENED)
    _run(None, DryRunSender())
    later = _remind(conv, PHASE_CLOSING)
    _run(None, DryRunSender(), now=NOW + timedelta(hours=3), reminder_id=later.id,
         triggered_by_id=joined.participant_id, audience=lambda c: {joined.participant_id})
    assert _rows(later) == [(joined.id, 'email', 'not_sent_limit')]


def test_other_reminders_keep_their_link_the_next_day(app):
    conv = _conversation()
    joined = _join(conv, None, ('email', PHASE_OPENED))
    reminder = _remind(conv, PHASE_OPENED)
    _run(None, DryRunSender())
    _run(None, DryRunSender(), now=NOW + timedelta(days=1))
    assert _rows(reminder) == [(joined.id, 'email', 'dry_run')]


STATE = '/api/v1/admin/conversations/{}/reminder-dry-run'
RUN = '/api/v1/admin/conversations/{}/reminder-dry-runs'
SETTINGS = '/api/v1/reminder-settings'


def test_the_staff_dry_run_has_no_unanswered_type(admin_client, app):
    """Its result is shown per username: for this type that would say who has many
    statements left."""
    conv = _conversation(reminder_wiki='nlwiki')
    organizer = _person()
    db.session.add(AdminRole(participant_id=organizer.id, conversation_id=conv.id,
                             role='organizer'))
    _join(conv, organizer, MAIL, TALK, ('email', PHASE_OPENED))
    state = admin_client.get(STATE.format(conv.id)).get_json()['data']
    assert UNANSWERED not in state['reminderTypes'] and UNANSWERED not in state['counts']
    assert PHASE_OPENED in state['reminderTypes']
    response = admin_client.post(RUN.format(conv.id), json={'reminderType': UNANSWERED})
    assert response.status_code == 400
    assert Reminder.query.count() == 0 and ReminderDelivery.query.count() == 0
    assert UNANSWERED in REMINDER_TYPES and UNANSWERED not in STAFF_RUN_TYPES
    with pytest.raises(ValueError):
        reminder_staff_run.run_staff_dry_run(
            conv, UNANSWERED, phase_key='submission', now=NOW, triggered_by=organizer,
            admin_usernames=[], active_phases=lambda c: {'submission'}, email_cap=20,
            paused=False)


def test_the_settings_payload_gives_the_number_and_nothing_about_the_callers_count(
        client, app):
    conv = _conversation()
    person = _person(mw_username='Anna')
    _join(conv, person, MAIL)
    login(client, 'Anna')
    with patch('app.PolisServerClient.get_statement_progress_for_participants',
               side_effect=AssertionError('the settings page never asks Polis')):
        data = client.get(SETTINGS).get_json()['data']
    # `mailPaused` is the caller's own wiki-mail pause (#580): no count either.
    assert set(data) == {'consultations', 'mailPaused', 'unansweredThreshold'}
    assert data['mailPaused'] is False
    assert data['unansweredThreshold'] == N
    assert set(data['consultations'][0]) == {'slug', 'title', 'settings'}


def test_the_command_line_run_looks_the_count_up_in_one_query_and_stays_a_dry_run(app):
    """`flask process-reminders`, as the scheduled job would run it."""
    app.config['PARTICIAPI_SUB_SECRET'] = 'test-only-secret'
    conv = _conversation()
    over_id, under_id = _join(conv, None, MAIL).id, _join(conv, None, MAIL).id
    reminder = _remind(conv, day=_utc_now().date())
    asked = []

    def progress(self, zinvite, subjects):
        asked.append((zinvite, list(subjects)))
        import app as app_module
        names = {app_module._progress_subject(joined.participant, conv): joined.id
                 for joined in Participation.query.filter_by(conversation_id=conv.id)}
        left = {over_id: TELLING, under_id: 1}
        return {name: {'total': 40, 'voted': 40 - left[names[name]],
                       'remaining': left[names[name]]} for name in subjects}

    from db import ReminderWikiApproval
    db.session.add(ReminderWikiApproval(wiki='metawiki', reference='#582'))
    db.session.commit()
    with patch('services.reminder_wikis.AUTOMATED_SEND_WIKIS', {'metawiki': '#582'}), \
         patch('app.PolisServerClient.get_statement_progress_for_participants', progress):
        result = app.test_cli_runner().invoke(args=['process-reminders'])
    assert result.exit_code == 0, result.output
    assert _rows(reminder) == [(over_id, 'email', 'dry_run')]
    assert asked[0][0] == conv.polis_id and len(asked[0][1]) == 2
    assert str(TELLING) not in result.output


# ── Its own tick ──────────────────────────────────────────────────────────────

JOIN = '/api/v1/conversations/{}/participation'


def test_neither_join_tick_switches_it_on(client, app):
    conv = _conversation()
    person = _person(mw_username='Bram')
    login(client, 'Bram', emailable=True)
    response = client.post(JOIN.format(conv.slug), json={
        'consent': True, 'pseudonym': 'calm-otter', 'notifyEmail': True,
        'notifyTalkPage': True})
    assert response.status_code == 201, response.get_json()
    joined = Participation.query.filter_by(participant_id=person.id).one()
    stored = {(row.channel, row.reminder_type)
              for row in ReminderOptIn.query.filter_by(participation_id=joined.id)}
    assert stored == {(channel, kind) for channel in ('email', 'talk')
                      for kind in JOIN_TICK_TYPES}
    assert UNANSWERED not in JOIN_TICK_TYPES
    assert recipients(conv, 'email', UNANSWERED) == []
    assert recipients(conv, 'talk', UNANSWERED) == []
    # Far over the number, and still nothing: they never asked for this reminder.
    reminder = _remind(conv)
    _run(Polis({joined.id: TELLING}))
    assert _rows(reminder) == []


def test_a_talk_page_note_needs_the_persons_own_tick_for_it(client, app):
    conv = _conversation()
    person = _person(mw_username='Carla')
    joined = _join(conv, person)
    reminder_settings.opt_in(joined, ['talk'])               # the join tick for talk pages
    db.session.add(ReminderOptIn(participation_id=joined.id, channel='email',
                                 reminder_type=UNANSWERED))   # wiki-mail: their own tick
    db.session.commit()
    polis = Polis({joined.id: TELLING})
    first = _remind(conv)
    _run(polis)
    assert _rows(first) == [(joined.id, 'email', 'dry_run')]  # no talk-page note
    # They tick the talk-page box of this reminder on their settings page.
    login(client, 'Carla')
    settings = reminder_settings.settings_of(joined)
    settings['talk'][UNANSWERED] = True
    response = client.put(f'{SETTINGS}/{conv.slug}', json={'settings': settings})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['data']['settings']['talk'][UNANSWERED] is True
    second = _remind(conv, day=DAY + timedelta(days=1))
    _run(polis, now=NOW + timedelta(days=1))
    assert (joined.id, 'talk', 'dry_run') in _rows(second)


def test_an_access_code_account_never_gets_it(client, app):
    conv = _conversation()
    account = _person(mw_user_id=None, mw_username=None, account_kind=ACCOUNT_KIND_VOUCHER,
                      conversation_id=conv.id)
    joined = _join(conv, account, MAIL, TALK)                # rows it could never make itself
    assert recipients(conv, 'email', UNANSWERED) == []
    assert recipients(conv, 'talk', UNANSWERED) == []
    reminder = _remind(conv)
    _run(Polis({joined.id: TELLING}))
    assert _rows(reminder) == []
    assert not reminder_settings.can_get_reminders(account)


# ── Access lost: the final message only (Q70) ────────────────────────────────

POLICY = 'policy-for-tests'


@pytest.fixture(params=('invite_only', 'wiki_based'))
def lost(request, app):
    """A gated consultation with two people who joined and asked for every reminder: one
    still has access, the other has lost it. canivote must never be asked."""
    gating = request.param
    conv = _conversation(access_policy='invite_only', gated=True, gating_type=gating,
                         eligibility_event_id=POLICY if gating == 'wiki_based' else None)
    every = [(channel, kind) for channel in ('email', 'talk') for kind in REMINDER_TYPES]
    stays, loses = _person(), _person()
    kept, gone = _join(conv, stays, *every), _join(conv, loses, *every)
    if gating == 'invite_only':
        db.session.add(ConversationInvite(conversation_id=conv.id, mw_user_id=stays.mw_user_id,
                                          mw_username=stays.mw_username))
    else:
        checked = _utc_now()
        for person, verdict in ((stays, 'eligible'), (loses, 'not_eligible')):
            db.session.add(EligibilityVerdict(
                participant_id=person.id, policy_id=POLICY, verdict=verdict,
                failed_rules=[], unmeasured_rules=[], checked_at=checked, attempted_at=checked))
        app.config['ACCOUNT_ELIGIBILITY_URL'] = 'https://canivote.example'
    db.session.commit()
    with patch('services.eligibility.requests.get',
               side_effect=AssertionError('a reminder never asks canivote')):
        yield {'conv': conv, 'kept': kept, 'gone': gone}


def test_lost_access_is_read_from_what_is_stored(lost):
    assert lost_access(lost['conv'], lost['gone']) is True
    assert lost_access(lost['conv'], lost['kept']) is False


@pytest.mark.parametrize('kind', [PHASE_OPENED, PHASE_CLOSING, UNANSWERED])
def test_someone_who_lost_access_gets_no_reminder_that_asks_them_to_take_part(lost, kind):
    conv, kept, gone = lost['conv'], lost['kept'], lost['gone']
    for channel in ('email', 'talk'):
        assert recipients(conv, channel, kind) == [kept]
    reminder = _remind(conv, kind)
    sender = Recording()
    _run(Polis({kept.id: TELLING, gone.id: TELLING}), sender)
    assert _rows(reminder) == [(kept.id, 'email', 'dry_run'), (kept.id, 'talk', 'dry_run')]
    assert {call['participation'].id for call in sender.calls} == {kept.id}


def test_someone_who_lost_access_still_gets_the_final_message(lost):
    conv, kept, gone = lost['conv'], lost['kept'], lost['gone']
    for channel in ('email', 'talk'):
        assert recipients(conv, channel, RESULTS) == [kept, gone]
    reminder = _remind(conv, RESULTS)
    sender = Recording()
    _run(None, sender, phases=lambda c: {'public_results', 'closed'})
    assert _rows(reminder) == sorted(
        (joined.id, channel, 'dry_run') for joined in (kept, gone)
        for channel in ('email', 'talk'))


def test_access_lost_after_the_reminder_was_recorded_stops_the_message(app):
    conv = _conversation(access_policy='invite_only', gated=True, gating_type='invite_only')
    person = _person()
    invite = ConversationInvite(conversation_id=conv.id, mw_user_id=person.mw_user_id,
                                mw_username=person.mw_username)
    db.session.add(invite)
    joined = _join(conv, person, ('email', PHASE_OPENED))
    reminder = _remind(conv, PHASE_OPENED)

    # A run that is paused right after recording; the invitation goes before the hand-out.
    paused = iter([False, True])
    run_batch(DAY, now=NOW, active_phases=lambda c: {'submission'}, sender=Recording(),
              email_cap=20, approved=APPROVED, paused=lambda: next(paused))
    assert _rows(reminder) == [(joined.id, 'email', 'pending')]
    db.session.delete(invite)
    db.session.commit()
    sender = Recording()
    _run(None, sender)
    assert _rows(reminder) == [(joined.id, 'email', 'skipped_optout')]
    assert sender.calls == []


def test_an_open_consultation_asks_nothing_about_access(app):
    conv = _conversation()
    joined = _join(conv, None, ('email', PHASE_OPENED))
    with patch('services.reminders.lost_access',
               side_effect=AssertionError('not gated: nobody can lose access')):
        assert recipients(conv, 'email', PHASE_OPENED) == [joined]
