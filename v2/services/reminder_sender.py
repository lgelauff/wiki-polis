"""The reminder senders (#577): what a sender is, the dry run, and the real one.

``run_batch`` (services/reminder_batch.py) is handed a ``Sender`` and stores the
``Outcome`` it returns. ``DryRunSender`` records what it would send and calls no
wiki. ``LiveSender`` is the real one, through the Proto bot's MediaWiki client.

``LiveSender`` is built in one place only: a super admin's real send to a
consultation's staff (``run_staff_send`` in services/reminder_staff_run.py, #576).
``flask process-reminders`` and the staff dry run use ``DryRunSender``.
tests/test_reminder_send_path.py fails if that changes.

Per message:

- Wiki-mail: check on the consultation's wiki that the account can receive
  wiki-mail; if not, check on Meta and send from there. Neither: ``not_emailable``,
  but only when Meta's answer is about the account itself (it carries its user id).
  No such account there, or no usable answer: ``api_error``/``no_such_account``.
  If the check passed and the wiki still refuses the mail, the person muted the
  bot or refuses mail from new accounts: ``refused``, with no retry from Meta.
- Talk page: skip a page that keeps bots out ({{nobots}}, {{bots|…}}) or is in
  the wiki's MassMessage opt-out category (``nobots``). Posts on one wiki are
  spaced by that wiki's interval (services/reminder_wikis.py).
- The note for an account that cannot receive wiki-mail (#579,
  ``not_emailable_note``) is a talk-page post like any other: the same opt-outs,
  the same spacing. The batch decides whether and when it is posted.
- Any other failure keeps the client's reason (``blocked``, ``throttled``,
  ``lagged``, ``outcome_unknown``, ``api_error``), the wiki's code, and which
  wiki answered (``sent_via``), so a block on Meta stops Meta.
- Special:Mute is private, so it can only stop wiki-mail (the wiki refuses the
  mail); on a talk page the opt-outs are {{nobots}}/{{bots}} and the category.

Use it as a context manager, so every client it opened is closed.

It never logs a username or message text.
"""

import time
from dataclasses import dataclass
from typing import Callable, Protocol

from db import Participation, Reminder
from services import reminder_wikis
from services.reminder_messages import (
    MessageSettings, ReminderMessage, build_email, build_not_emailable_note, build_talk,
)
from services.wiki_bot import BLOCKED, FALLBACK_WIKI, NOT_EMAILABLE, NOBOTS, WikiBotError

# error_code of an api_error: the wiki's answer named no account to check.
NO_SUCH_ACCOUNT = 'no_such_account'

ClientFor = Callable[[str, str], object]    # (wiki, channel) -> WikiBotClient


@dataclass(frozen=True)
class Outcome:
    # From a sender: sent | dry_run | failed. The batch also settles rows with
    # statuses of its own (skipped_optout, skipped_expired, not_sent_limit, combined).
    status: str
    reason: str | None = None
    error_code: str | None = None
    sent_via: str | None = None


class Sender(Protocol):
    def send(self, *, channel: str, wiki: str, participation: Participation,
             reminders: list[Reminder]) -> Outcome: ...

    def not_emailable_note(self, *, wiki: str, participation: Participation) -> Outcome:
        """Post the one talk-page note of #579. Handed no reminder: the note names none."""
        ...


class DryRunSender:
    """Records the send it would make; no network call."""

    def send(self, *, channel, wiki, participation, reminders):
        return Outcome('dry_run', sent_via=wiki)

    def not_emailable_note(self, *, wiki, participation):
        return Outcome('dry_run', sent_via=wiki)


class LiveSender:
    def __init__(self, *, client_for: ClientFor, messages: MessageSettings,
                 approved: dict[str, str] | None = None,
                 destination_allowed: Callable[[str], bool] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self._client_for = client_for
        self._messages = messages
        self._approved = approved
        self._destination_allowed = destination_allowed
        self._sleep = sleep
        self._clock = clock
        self._clients: dict[tuple[str, str], object] = {}
        self._last_post: dict[str, float] = {}
        self._mail_blocked: set[str] = set()   # wikis where the bot is blocked from mail

    def __enter__(self) -> 'LiveSender':
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        for client in self._clients.values():
            close = getattr(client, 'close', None)
            if close:
                close()
        self._clients.clear()

    def _client(self, wiki: str, channel: str):
        key = (wiki, channel)
        if key not in self._clients:
            self._clients[key] = self._client_for(wiki, channel)
        return self._clients[key]

    def send(self, *, channel, wiki, participation, reminders) -> Outcome:
        # Build first so a bad message fails before any wiki is asked.
        build = build_email if channel == 'email' else build_talk
        try:
            message = build(reminders, self._messages)
        except ValueError:
            return Outcome('failed', reason='api_error', error_code='bad_message')
        return self._deliver(channel, wiki, participation.participant.mw_username, message)

    def not_emailable_note(self, *, wiki, participation) -> Outcome:
        return self._deliver('talk', wiki, participation.participant.mw_username,
                             build_not_emailable_note(self._messages))

    def _deliver(self, channel: str, wiki: str, username: str, message: ReminderMessage) -> Outcome:
        """Both kinds of talk post use the same opt-outs, spacing and error handling.
        Only an account check can fall back to Meta, never a failed write."""
        try:
            if self._destination_allowed and not self._destination_allowed(wiki):
                return Outcome('failed', reason='api_error', error_code='wiki_not_approved')
            if channel != 'email':
                return self._talk(wiki, username, message)

            client = self._client(wiki, 'email')
            can_mail = client.mail_status(username)
            if can_mail is not True and wiki != FALLBACK_WIKI:
                wiki = FALLBACK_WIKI
                if self._destination_allowed and not self._destination_allowed(wiki):
                    return Outcome('failed', reason='api_error', error_code='wiki_not_approved')
                if wiki in self._mail_blocked:
                    return Outcome('failed', reason=BLOCKED, sent_via=wiki)
                client = self._client(wiki, 'email')
                can_mail = client.mail_status(username)
            if can_mail is None:
                # A missing account says nothing about mail preferences (#579).
                return Outcome('failed', reason='api_error', error_code=NO_SUCH_ACCOUNT,
                               sent_via=wiki)
            if not can_mail:
                return Outcome('failed', reason=NOT_EMAILABLE, sent_via=wiki)
            return self._email(client, username, message)
        except WikiBotError as exc:
            if channel == 'email' and exc.reason == BLOCKED:
                # Remember a block on Meta even when it was only the fallback.
                self._mail_blocked.add(wiki)
            return Outcome('failed', reason=exc.reason, error_code=exc.code, sent_via=wiki)

    def _email(self, client, username, message) -> Outcome:
        try:
            client.send_email(username, subject=message.subject, text=message.body)
        except WikiBotError as exc:
            if exc.reason == NOT_EMAILABLE:
                # The check said yes and the wiki said no: the person muted the bot or
                # refuses mail from new accounts. The wiki does not say which.
                return Outcome('failed', reason='refused', error_code=exc.code,
                               sent_via=client.wiki)
            raise
        return Outcome('sent', sent_via=client.wiki)

    def _talk(self, wiki, username, message) -> Outcome:
        client = self._client(wiki, 'talk')
        if not client.talk_page_allows_bot(username) or client.talk_page_opted_out(username):
            return Outcome('failed', reason=NOBOTS, sent_via=wiki)
        self._wait_for_turn(wiki)
        try:
            client.post_talk_section(username, title=message.subject,
                                     text=f'{message.body} ~~~~', summary=message.summary)
        finally:
            # A failed or unknown write still counts: the wiki may have acted on it.
            self._last_post[wiki] = self._clock()
        return Outcome('sent', sent_via=wiki)

    def _wait_for_turn(self, wiki: str) -> None:
        last = self._last_post.get(wiki)
        if last is None:
            return
        gap = reminder_wikis.talk_edit_interval(wiki, self._approved)
        wait = last + gap - self._clock()
        if wait > 0:
            self._sleep(wait)
