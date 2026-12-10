"""Check that the bot's talk-page posts exist (#589 part b).

A scheduled job (``flask check-talk-posts``) compares the delivery rows that say a talk-page
note was posted (channel ``talk``, status ``sent``; a dry run never has that status) with
the bot account's own edits on that wiki, read with ``list=usercontribs``. A row with no
edit is a post the log says was made and the wiki does not show: someone should look into
it. Nothing is resent and no row is changed.

One request per wiki per run, without logging in, and only for a wiki that has rows to
check. Anonymous requests get at most 500 edits. If the bot made more talk-page edits than
that since the oldest row, the answer is cut off: rows older than the oldest edit returned
are counted as not checked, and the run says it could not finish. It never asks again.

How a row is matched: the delivery row stores no revision id, only the time its run started
(``attempted_at``) and the wiki (``sent_via``). So a row matches an edit by the bot on that
person's talk page made between a little before the run started and ``EDIT_AFTER`` later,
and each edit answers one row at most. A talk page that redirects elsewhere (a renamed
account) gets its post on the target page, and shows up here as missing.

Usernames and page titles are compared in memory only. The result holds counts and wiki
keys; nothing here logs or returns a name or a title.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from db import Participant, Participation, ReminderDelivery, db
from services.wiki_bot import WIKI_HOSTS, WikiBotClient, WikiBotError

WINDOW_HOURS = 50                      # a daily job reads every post twice
EDIT_BEFORE = timedelta(minutes=5)     # the app's clock against the wiki's
EDIT_AFTER = timedelta(hours=12)       # a row's time is its run's start; the post comes later

ClientFor = Callable[[str], object]    # wiki -> a client with talk_edits_by()


def default_client_for(user_agent: str) -> ClientFor:
    """Clients that read without logging in: the bot's edits are public."""
    def make(wiki: str) -> WikiBotClient:
        return WikiBotClient(wiki, credentials=None, user_agent=user_agent)
    return make


@dataclass
class TalkCheckResult:
    checked: int = 0          # posts compared with the wiki
    missing: int = 0          # of those, posts with no edit
    not_checked: int = 0      # posts the one request did not reach, or on a wiki that failed
    unlinked: int = 0         # rows no longer linked to a person: nothing to compare
    unknown_wiki: int = 0     # rows on a wiki the bot does not know
    no_account: bool = False  # posts to check, but no bot account is set
    failed_wikis: dict[str, str] = field(default_factory=dict)   # wiki -> reason or code
    cut_off_wikis: list[str] = field(default_factory=list)       # more edits than one request

    @property
    def incomplete(self) -> bool:
        return bool(self.failed_wikis or self.cut_off_wikis)

    @property
    def alert(self) -> bool:
        return bool(self.missing or self.incomplete)

    @property
    def outcome(self) -> str:
        """For the audit row: missing | incomplete | ok | nothing."""
        if self.missing:
            return 'missing'
        if self.incomplete:
            return 'incomplete'
        return 'ok' if self.checked else 'nothing'


def _page_key(name: str) -> str:
    """A username as MediaWiki writes it in a title: spaces, first letter upper case."""
    name = ' '.join(name.replace('_', ' ').split())
    return name[:1].upper() + name[1:]


def _posts(since: datetime, now: datetime):
    return (
        db.session.query(ReminderDelivery.sent_via, ReminderDelivery.attempted_at,
                         Participant.mw_username)
        .outerjoin(Participation, ReminderDelivery.participation_id == Participation.id)
        .outerjoin(Participant, Participation.participant_id == Participant.id)
        .filter(ReminderDelivery.channel == 'talk', ReminderDelivery.status == 'sent',
                ReminderDelivery.attempted_at >= since, ReminderDelivery.attempted_at <= now)
        .all()
    )


def _count_missing(posts: dict[str, list[datetime]], edits: dict[str, list[datetime]],
                   reached: datetime | None) -> tuple[int, int, int]:
    """(checked, missing, not reached) for one wiki. ``reached`` is the oldest edit of a
    cut-off answer: an unmatched post that may have an older edit was not checked."""
    checked = missing = not_reached = 0
    for page, times in posts.items():
        free = sorted(edits.get(page, ()))
        for posted in sorted(times):
            match = next((edit for edit in free
                          if posted - EDIT_BEFORE <= edit <= posted + EDIT_AFTER), None)
            if match is not None:
                free.remove(match)
                checked += 1
            elif reached is not None and posted - EDIT_BEFORE < reached:
                not_reached += 1
            else:
                checked += 1
                missing += 1
    return checked, missing, not_reached


def run_talk_check(*, now: datetime, bot_account: str | None, client_for: ClientFor,
                   window: timedelta = timedelta(hours=WINDOW_HOURS)) -> TalkCheckResult:
    """Compare the talk posts logged in the last ``window`` with the bot's edits.

    ``now`` is naive UTC, like the delivery rows. ``client_for(wiki)`` gives a client whose
    ``talk_edits_by(account, since=)`` returns ``(edits, complete)``; it is called once per
    wiki that has posts to check, and closed afterwards.
    """
    result = TalkCheckResult()
    per_wiki: dict[str, dict[str, list[datetime]]] = defaultdict(lambda: defaultdict(list))
    for wiki, posted, username in _posts(now - window, now):
        if wiki not in WIKI_HOSTS:
            result.unknown_wiki += 1
        elif not username:
            result.unlinked += 1
        else:
            per_wiki[wiki][_page_key(username)].append(posted)
    if not per_wiki:
        return result
    if not bot_account:
        result.no_account = True
        return result

    for wiki in sorted(per_wiki):
        posts = per_wiki[wiki]
        total = sum(len(times) for times in posts.values())
        oldest = min(min(times) for times in posts.values())
        client = None
        try:
            client = client_for(wiki)
            found, complete = client.talk_edits_by(bot_account, since=oldest - EDIT_BEFORE)
        except WikiBotError as exc:
            result.failed_wikis[wiki] = exc.code or exc.reason
            result.not_checked += total
            continue
        finally:
            close = getattr(client, 'close', None)
            if close:
                close()
        edits: dict[str, list[datetime]] = defaultdict(list)
        for page, edited in found:
            edits[_page_key(page)].append(edited)
        reached = None
        if not complete:
            result.cut_off_wikis.append(wiki)
            reached = min((edited for _, edited in found), default=now)
        checked, missing, not_reached = _count_missing(posts, edits, reached)
        result.checked += checked
        result.missing += missing
        result.not_checked += not_reached
    return result
