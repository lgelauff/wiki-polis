"""Site admins' download of who agreed to updates for one consultation (#323).

The one place where usernames of participants leave the app in bulk. It exists for
checking who the bot should reach, and for sending an update by hand. Rules:

- One consultation per file. An opt-in counts only for the consultation it was given in.
- "Agreed" on a channel means: the person has every update type (``UPDATE_TYPES``) ticked
  on that channel for this consultation (``reminder_optins``; the join tick sets them
  all). Someone who switched one off has not agreed to "updates" in general, so they are
  left out.
- The same people as ``reminders.recipients`` otherwise: joined, a Wikimedia account,
  not a demo account, no active ban; a practice consultation has nobody. Access-code
  accounts never.
- Usernames only. Nothing here reads or writes a pseudonym, a participation id, a Polis
  id or the order in which people joined: rows are sorted by username. People who
  declined to reveal their identity are included, by username, like everyone else.
- The channels stay apart: a column each in the CSV, and the plain list holds talk-page
  opt-ins only. The file says who agreed, not who can be reached.
- Nothing is kept: the file is built in memory for one request.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime

from db import Participant, Participation, ReminderOptIn
from services.access import is_demo_conversation
from services.reminders import PHASE_CLOSING, PHASE_OPENED, RESULTS, eligible_participations

FILE_CSV = 'csv'
FILE_TALK_LIST = 'talk_list'
FILES = (FILE_CSV, FILE_TALK_LIST)

# The message types that together are "updates" here. Named one by one on purpose: a new
# reminder type does not join this set by itself. Someone who never ticked the new type
# has still agreed to these, and the new type alone puts nobody in a file.
UPDATE_TYPES = (PHASE_OPENED, PHASE_CLOSING, RESULTS)

CSV_COLUMNS = ('username', 'agreed_to_wiki_mail', 'agreed_to_talk_page', 'consultation',
               'made_utc')
# A spreadsheet program reads a cell that starts with one of these as a formula.
_FORMULA_START = ('=', '+', '-', '@', '\t', '\r')


class UnknownFile(ValueError):
    """The request names no file this download has."""


@dataclass(frozen=True)
class Agreed:
    username: str
    email: bool
    talk: bool


@dataclass(frozen=True)
class Download:
    filename: str
    mimetype: str
    body: bytes
    rows: int                 # accounts in the file
    counts: dict[str, int]    # of them, per channel the file covers


def agreed_accounts(conversation) -> list[Agreed]:
    """Everyone who agreed to updates on at least one channel, by username."""
    if is_demo_conversation(conversation):
        return []
    ticks = (
        eligible_participations(conversation)
        .join(ReminderOptIn, ReminderOptIn.participation_id == Participation.id)
        .filter(ReminderOptIn.reminder_type.in_(UPDATE_TYPES))
        .with_entities(Participant.id, Participant.mw_username,
                       ReminderOptIn.channel, ReminderOptIn.reminder_type)
    )
    names: dict[int, str] = {}
    ticked: dict[tuple[int, str], set[str]] = {}
    for person_id, username, channel, reminder_type in ticks:
        names[person_id] = username
        ticked.setdefault((person_id, channel), set()).add(reminder_type)
    every_type = set(UPDATE_TYPES)
    people = []
    for person_id, username in names.items():
        # A name with a line break in it, also at its end, is no wiki username, and
        # would put a line of its own choosing, or an empty one, into the talk-page list.
        if username.splitlines() != [username]:
            continue
        email = ticked.get((person_id, 'email')) == every_type
        talk = ticked.get((person_id, 'talk')) == every_type
        if email or talk:
            people.append(Agreed(username, email, talk))
    return sorted(people, key=lambda person: (person.username.casefold(), person.username))


def counts(conversation) -> dict[str, int]:
    """How many accounts agreed per channel: what the screen shows before a download."""
    return _counts(agreed_accounts(conversation))


def _counts(people: list[Agreed]) -> dict[str, int]:
    return {'email': sum(person.email for person in people),
            'talk': sum(person.talk for person in people)}


def spreadsheet_safe(value: str) -> str:
    """The value with a single quote put in front when a spreadsheet program would read
    it as a formula. A value that already starts with a single quote gets one too, so
    the rule back is the same for every cell: starts with a single quote, drop one."""
    return f"'{value}" if value.startswith(_FORMULA_START + ("'",)) else value


def _csv(conversation, people: list[Agreed], made_at: datetime) -> bytes:
    out = io.StringIO(newline='')
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator='\r\n')
    writer.writerow(CSV_COLUMNS)
    made = made_at.strftime('%Y-%m-%dT%H:%M:%SZ')
    for person in people:
        writer.writerow([
            spreadsheet_safe(person.username),
            'yes' if person.email else 'no',
            'yes' if person.talk else 'no',
            spreadsheet_safe(conversation.slug),
            made,
        ])
    # With a byte order mark: without it Excel reads the file in the local 8-bit
    # encoding and garbles every username outside ASCII.
    return out.getvalue().encode('utf-8-sig')


def _talk_list(people: list[Agreed]) -> bytes:
    # No byte order mark: the list is pasted into a wiki page, where it would become
    # part of the first name.
    return ''.join(f'User talk:{person.username}\n' for person in people).encode('utf-8')


def build(conversation, file: str | None, made_at: datetime) -> Download:
    """One file for one consultation, in memory. ``made_at`` is UTC."""
    if file not in FILES:
        raise UnknownFile(file)
    people = agreed_accounts(conversation)
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', conversation.slug or '') or 'consultation'
    stamp = made_at.strftime('%Y%m%dT%H%M%SZ')
    if file == FILE_CSV:
        return Download(f'updates-agreed-{slug}-{stamp}.csv', 'text/csv',
                        _csv(conversation, people, made_at), len(people), _counts(people))
    listed = [person for person in people if person.talk]
    return Download(f'updates-talk-pages-{slug}-{stamp}.txt', 'text/plain',
                    _talk_list(listed), len(listed), {'talk': len(listed)})
