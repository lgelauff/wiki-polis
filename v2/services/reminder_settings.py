"""A person's own reminder choices (#576 part b): per consultation, channel and message type.

A choice is a row in ``reminder_optins``; no row means no. The join ticks create the
first rows (``opt_in``), and the person changes them on their reminder settings page
(``own_settings``, ``replace``). ``services.reminders.recipients`` reads the same rows
when a reminder is recorded and again just before it is sent.

Everything here works on one person's own participations. Nothing lists other people's
choices, and nothing is written about who changed what or when. Nobody but the person
sees their choices, with one exception: the super-admin staff dry run
(services/reminder_staff_run.py) shows staff members' own choices for the message type
it is run for, as it did before per channel. And site admins can download, per
consultation, who has every message type ticked on a channel (services/updates_download.py,
#323): by username, without the types.
"""

from collections.abc import Iterable

from sqlalchemy.exc import IntegrityError

from db import (
    ACCOUNT_KIND_WIKIMEDIA, Conversation, Participant, Participation, REMINDER_CHANNELS,
    ReminderOptIn, db,
)
from services.reminders import JOIN_TICK_TYPES, REMINDER_TYPES

Settings = dict[str, dict[str, bool]]     # channel -> message type -> on
PRACTICE = 'demo'                         # Conversation.access_policy of a practice consultation


def can_get_reminders(participant: Participant) -> bool:
    """Only a Wikimedia account gets reminders: an access-code or practice account has
    no wiki-mail and no talk page (the same rule as ``reminders.recipients``)."""
    return (participant.account_kind == ACCOUNT_KIND_WIKIMEDIA
            and bool(participant.mw_username) and not participant.is_demo)


def opt_in(participation: Participation, channels: Iterable[str]) -> None:
    """The join ticks: a ticked channel is on for the message types the join screen
    covers (``JOIN_TICK_TYPES``). "Unanswered items" is not one of them: a person
    switches it on themselves, per channel, on their reminder settings page (#602).
    Adds to the session; the caller commits it with the participation."""
    for channel in channels:
        if channel not in REMINDER_CHANNELS:
            raise ValueError(f'unknown channel: {channel}')
        for reminder_type in JOIN_TICK_TYPES:
            db.session.add(ReminderOptIn(participation_id=participation.id, channel=channel,
                                         reminder_type=reminder_type))


def _as_settings(pairs: Iterable[tuple[str, str]]) -> Settings:
    on = set(pairs)
    return {channel: {reminder_type: (channel, reminder_type) in on
                      for reminder_type in REMINDER_TYPES}
            for channel in REMINDER_CHANNELS}


def settings_of(participation: Participation) -> Settings:
    """Every channel and message type, on or off, for one participation."""
    rows = ReminderOptIn.query.filter_by(participation_id=participation.id)
    return _as_settings((row.channel, row.reminder_type) for row in rows)


def own_settings(participant: Participant) -> list[tuple[Conversation, Settings]]:
    """The consultations this person joined, each with their choices, by title.

    Only this person's participations are read: the list never holds a consultation
    they did not join. Practice consultations are left out: opening one joins it
    without the reminder ticks, and no reminder is meant for practice.
    """
    joined = (
        db.session.query(Participation, Conversation)
        .join(Conversation, Conversation.id == Participation.conversation_id)
        .filter(Participation.participant_id == participant.id,
                Conversation.access_policy != PRACTICE)
        .order_by(Conversation.title, Conversation.id)
        .all()
    )
    chosen: dict[int, list[tuple[str, str]]] = {}
    if joined:
        rows = ReminderOptIn.query.filter(
            ReminderOptIn.participation_id.in_([p.id for p, _ in joined]))
        for row in rows:
            chosen.setdefault(row.participation_id, []).append((row.channel, row.reminder_type))
    return [(conversation, _as_settings(chosen.get(participation.id, ())))
            for participation, conversation in joined]


def own_participation(participant: Participant, slug: str) -> Participation | None:
    """This person's participation in the consultation with this slug, or None.

    One query, so "no such consultation" and "not joined" cannot be told apart by the
    caller, and another person's participation is never returned. A practice
    consultation counts as not joined here (see ``own_settings``).
    """
    return (
        Participation.query
        .join(Conversation, Conversation.id == Participation.conversation_id)
        .filter(Conversation.slug == slug,
                Conversation.access_policy != PRACTICE,
                Participation.participant_id == participant.id)
        .first()
    )


def replace(participation: Participation, wanted: Settings) -> Settings:
    """Store exactly these choices for one participation and commit.

    ``wanted`` names every channel and every message type (the API checks that).
    """
    keep = {(channel, reminder_type)
            for channel in REMINDER_CHANNELS for reminder_type in REMINDER_TYPES
            if wanted[channel][reminder_type] is True}
    try:
        _store(participation, keep)
    except IntegrityError:
        # The same person saved from two tabs at once and both added the same row.
        db.session.rollback()
        _store(participation, keep)
    return settings_of(participation)


def _store(participation: Participation, keep: set[tuple[str, str]]) -> None:
    have = set()
    for row in ReminderOptIn.query.filter_by(participation_id=participation.id):
        key = (row.channel, row.reminder_type)
        # A type this version does not know (from a newer version) is left alone.
        if row.reminder_type in REMINDER_TYPES and key not in keep:
            db.session.delete(row)
        else:
            have.add(key)
    for channel, reminder_type in sorted(keep - have):
        db.session.add(ReminderOptIn(participation_id=participation.id, channel=channel,
                                     reminder_type=reminder_type))
    db.session.commit()
