#!/usr/bin/env python3
"""Mail the people in an updates download personally, or post on their talk pages,
from your own computer.

The organizer downloads "who agreed to updates" for a consultation (the CSV of #323) and
runs this on their own machine. The mail or post still comes from the Proto bot account,
not from the organizer's own account: it logs in with the bot's bot password. Logging in,
sending and posting go through the platform's own wiki client (services/wiki_bot.py), so a
mail or post made from here leaves the wiki exactly as one the platform makes: the same API
calls, the same retry on a busy wiki, the same reason codes. What this adds is only what a
personal run needs:

- --channel mail (the default) mails the rows with agreed_to_wiki_mail = yes; --channel
  talk posts a new section on the user talk page of the rows with agreed_to_talk_page =
  yes. Each username once;
- --skip-finished, for a mail about voting, leaves out people with no statements left
  (statements_left = 0 in the download); without it everyone is mailed. Someone whose
  number the download could not look up (statements_left = error) is mailed;
- a dry run unless --send, and then it asks you to type SEND;
- --to USERNAME sends one test mail to that account only (with --channel talk: posts one
  section on that user's talk page), and needs no CSV;
- mail: one per --interval seconds (default 60, at least 5). Talk: one post per the wiki's
  talk-page interval (services/reminder_wikis.py, the value for a bot without approval:
  10 s on nlwiki and Meta); --interval can only make that slower;
- a log next to the CSV, named after the channel, the consultation and the message, so a
  fresh download of the same list resumes where the last run stopped, a different message
  starts over, and a mail run and a talk run never share a log.

Each send is written to the log before it starts ("attempt") and after it ends. A person
with an attempt and no outcome (the run was interrupted mid-send, or the wiki did not
answer) is not mailed again: check by hand whether they got it. An account that cannot
receive wiki-mail is logged as not_emailable and skipped. Any other failure is logged as
failed and stops the run; the next run tries that person again. Changing the message after
some mails went out would start a new log, so that needs --new-message.

Talk pages: the post is skipped and logged as nobots when the talk page keeps this bot out
({{nobots}}, or {{bots}} that does not allow it) or is in the wiki's MassMessage opt-out
category, exactly as the platform's reminders do. The section heading is --subject, the
edit summary is --summary (default: the subject), and " ~~~~" is added to the message so the
post is signed by the bot.

Run it from a checkout of the repository, with Python 3.9+ and `requests`
(python3 -m pip install --user requests). Use a plain-text message file (UTF-8), not RTF.
Wiki-mail is plain text: [[links]] and {{templates}} arrive as typed. A talk-page message
is wikitext: [[links]], {{templates}} and ''italics'' work as in any edit. On a Mac, put
`caffeinate -i` in front of a long run so the laptop does not sleep.

    python3 v2/tools/mail_from_updates_csv.py --csv who.csv --message msg.txt --subject "..."
    python3 v2/tools/mail_from_updates_csv.py --to YourName --message msg.txt --subject "..." --send
    python3 v2/tools/mail_from_updates_csv.py --channel talk --csv who.csv --message msg.txt --subject "..."

It asks for the bot password (Account@label and password) without showing it; typing it
on the command line would keep it in your shell history. --check-login makes a dry run log
in too. Do not open and re-save the CSV in a spreadsheet program: it changes usernames.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import hashlib
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from services import MW_USER_AGENT, reminder_wikis
    from services.wiki_bot import (
        BLOCKED,
        NOBOTS,
        NOT_EMAILABLE,
        OUTCOME_UNKNOWN,
        THROTTLED,
        WIKI_HOSTS,
        BotCredentials,
        WikiBotClient,
        WikiBotError,
    )
except ModuleNotFoundError as exc:  # pragma: no cover - only without requests installed
    sys.exit(f'Missing Python package: {exc.name}. Install it with:\n'
             f'    python3 -m pip install --user {exc.name}')

# The header of the updates download (services/updates_download.py, CSV_COLUMNS). It is
# repeated here so this script does not import the app's database layer; a test keeps
# the two the same.
EXPECTED_COLUMNS = ('username', 'agreed_to_wiki_mail', 'agreed_to_talk_page', 'consultation',
                    'made_utc', 'statements_left', 'short_title')
# The headers before the statements_left column (#689) and before the short_title column
# (#688): refused like any other header, with a line that says what to do.
_OLDER_HEADERS = (EXPECTED_COLUMNS[:-2], EXPECTED_COLUMNS[:-1])
# In the statements_left cell of someone whose number the download could not look up
# (updates_download.LEFT_ERROR); a test keeps the two the same.
LEFT_ERROR = 'error'
USER_AGENT = f'{MW_USER_AGENT} personal updates mail'
MIN_INTERVAL = 5.0

ATTEMPT = 'attempt'
SENT = 'sent'
FAILED = 'failed'   # the wiki refused it, so nothing was sent; the next run tries again
_STATUSES = {ATTEMPT, SENT, NOT_EMAILABLE, NOBOTS, FAILED}
MAIL = 'mail'
TALK = 'talk'
# The column of the download that holds each channel's agreement.
_AGREED_COLUMN = {MAIL: 1, TALK: 2}
# What the download's spreadsheet guard puts a quote before (updates_download._FORMULA_START,
# less the tab and carriage return no username has).
_FORMULA_START = ('=', '+', '-', '@')
_WIKITEXT = re.compile(r"\[\[|\]\]|\{\{|\}\}|''")

# What to do about a failure that waiting will not fix, by the client's code.
_HINTS = {
    'no_credentials': 'Give the bot password.',
    'not_a_bot_password': 'The name must be a bot password name: Account@label.',
    'login_failed': 'The bot password or its name is wrong, the bot password was removed, '
                    'or the wiki refuses logins for a while after too many tries.',
    'login_aborted': 'Log in with a bot password (Account@label), not the main password.',
    'permissiondenied': 'The bot password lacks the grant "Send email to other users".',
    'mailnologin': 'The bot account has no confirmed email address; the wiki only sends '
                   'wiki-mail from an account with one.',
    'assertuserfailed': 'The login was lost. Run the same command again.',
}
_TALK_HINTS = {
    **_HINTS,
    'permissiondenied': 'The bot password lacks the grants "Edit existing pages" and '
                        '"Create, edit, and move pages" (a talk page may not exist yet).',
    'protectedpage': 'That talk page is protected. Post there by hand if you want, then add '
                     'a line "sent", a tab and the username to the log, so the next run '
                     'skips them.',
}


class BadFile(ValueError):
    """The CSV is not an updates download, or not as it was downloaded."""


class BadLog(ValueError):
    """The log has a line this script did not write."""


def unquote(value: str) -> str:
    """Undo the download's spreadsheet guard: it puts a quote before every name that starts
    with a formula character or a quote, so every cell that starts with a quote got one."""
    return value[1:] if value.startswith("'") else value


def read_list(path: str | Path, skip_finished: bool = False,
              channel: str = MAIL) -> tuple[str, list[str], int, int]:
    """The consultation, the usernames that agreed to the channel (wiki-mail, or a post on
    their talk page), in file order, each once,
    how many of them were left out for having no statements left, and how many are
    mailed although the download could not look up their number. Both are 0 unless
    ``skip_finished``; a person without a number is never left out."""
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.reader(f))
    except UnicodeDecodeError as exc:
        raise BadFile('the file is not UTF-8: use the downloaded CSV as it is') from exc
    header = tuple(rows[0]) if rows else ()
    if header in _OLDER_HEADERS:
        raise BadFile(f'this download is from before the {EXPECTED_COLUMNS[len(header)]} '
                      'column: download the list again')
    if header != EXPECTED_COLUMNS:
        raise BadFile(f'not an updates download: header is {",".join(header)}')
    rows = [row for row in rows[1:] if any(row)]
    if any(len(row) != len(EXPECTED_COLUMNS) for row in rows):
        raise BadFile('a row has the wrong number of columns')
    if skip_finished and any(
            row[5] not in ('', LEFT_ERROR) and not (row[5].isascii() and row[5].isdigit())
            for row in rows):
        raise BadFile(f'statements_left must be a whole number, "{LEFT_ERROR}" or empty: '
                      'download the list again')
    if any(row[0].startswith(_FORMULA_START) for row in rows):
        # The download guards such names with a quote; without it, a spreadsheet program
        # re-saved the file, and the names can no longer be trusted.
        raise BadFile('the file was changed by a spreadsheet program: download it again')
    consultations = {row[3] for row in rows}
    if len(consultations) > 1:
        raise BadFile('the file mixes consultations')
    consultation = unquote(consultations.pop()) if consultations else ''
    column = _AGREED_COLUMN[channel]
    agreed = [row for row in rows if row[column] == 'yes' and unquote(row[0])]
    finished = {unquote(row[0]) for row in agreed
                if skip_finished and row[5].isdigit() and int(row[5]) == 0}
    errors = {unquote(row[0]) for row in agreed if skip_finished and row[5] == LEFT_ERROR}
    names = dict.fromkeys(unquote(row[0]) for row in agreed)
    return (consultation, [name for name in names if name not in finished], len(finished),
            len(errors - finished))


def log_path(csv_path: str | Path, consultation: str, subject: str, text: str,
             channel: str = MAIL) -> Path:
    """The log for this channel, this consultation and this message, next to the CSV. The
    download's own name changes with every download; this one does not."""
    digest = hashlib.sha256(f'{subject}\n{text}'.encode()).hexdigest()[:10]
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', consultation).strip('-') or 'consultation'
    return Path(csv_path).resolve().parent / f'updates-{channel}-{slug}-{digest}.log'


def read_log(log: Path) -> tuple[set[str], set[str]]:
    """Who not to mail again, and of those, who has an attempt but no outcome. A person
    whose last entry is "failed" was refused by the wiki and is in neither."""
    if not log.exists():
        return set(), set()
    last: dict[str, str] = {}
    for line in log.read_text(encoding='utf-8').splitlines():
        status, _, name = line.partition('\t')
        if status not in _STATUSES or not name:
            raise BadLog(f'{log.name} has a line this script did not write. Check it by hand '
                         'and remove that line.')
        last[name] = status
    done = {name for name, status in last.items() if status != FAILED}
    return done, {name for name, status in last.items() if status == ATTEMPT}


def sent_by_other_logs(log: Path) -> int:
    """Mails or posts already sent for this consultation and channel under another message
    (another log)."""
    prefix = log.name.rsplit('-', 1)[0] + '-'
    return sum(
        line.startswith(f'{SENT}\t')
        for other in log.parent.glob(f'{prefix}{"?" * 10}.log') if other != log
        for line in other.read_text(encoding='utf-8').splitlines())


def _append(out, status: str, name: str) -> None:
    out.write(f'{status}\t{name}\n')
    out.flush()
    os.fsync(out.fileno())


def _ends_mid_line(log: Path) -> bool:
    if not log.exists() or not log.stat().st_size:
        return False
    with open(log, 'rb') as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1) != b'\n'


def _hint(exc: WikiBotError, channel: str = MAIL) -> str:
    talk = channel == TALK
    if exc.reason == THROTTLED:
        if talk:
            return ('The wiki limits how many edits an account may make in a while. Run the '
                    'same command again later; it continues where it stopped.')
        return ('The wiki limits how many mails an account may send in a while (often per '
                'day). Run the same command again later; it continues where it stopped.')
    if exc.reason == BLOCKED:
        return (f'The bot account is blocked from {"editing" if talk else "sending mail"}; '
                'ask a wiki administrator.')
    if exc.reason == OUTCOME_UNKNOWN:
        if talk:
            return ('The wiki did not answer: check by hand whether the post is on this '
                    "person's talk page. The next run skips them.")
        return ('The wiki did not answer: check by hand whether this person got the mail. '
                'The next run skips them.')
    hints = _TALK_HINTS if talk else _HINTS
    return hints.get(exc.code or '', 'Run the same command again later to continue.')


def _mail(client, name: str, *, subject: str, text: str, summary: str) -> str:
    try:
        client.send_email(name, subject=subject, text=text)
    except WikiBotError as exc:
        if exc.reason != NOT_EMAILABLE:
            raise
        return NOT_EMAILABLE
    return SENT


def _post(client, name: str, *, subject: str, text: str, summary: str) -> str:
    """As the platform's reminders post (services/reminder_sender.py, the talk-page send)."""
    if not client.talk_page_allows_bot(name) or client.talk_page_opted_out(name):
        return NOBOTS
    client.post_talk_section(name, title=subject, text=f'{text} ~~~~', summary=summary)
    return SENT


def send_all(client, names: list[str], *, subject: str, text: str, log: Path | None,
             interval: float, channel: str = MAIL, summary: str | None = None,
             sleep: Callable[[float], None] = time.sleep,
             say: Callable[[str], None] = print) -> bool:
    """Mail each name, or post on each one's talk page. With a log, each send is logged
    before it starts and after it ends. False if the run stopped early."""
    deliver = _post if channel == TALK else _mail
    out = None
    if log is not None:
        mid_line = _ends_mid_line(log)
        out = open(log, 'a', encoding='utf-8')
        if mid_line:
            out.write('\n')   # a run died mid-line: next entry on a line of its own
    in_flight = False
    try:
        for i, name in enumerate(names, 1):
            if out is not None:
                _append(out, ATTEMPT, name)
            in_flight = True
            try:
                status = deliver(client, name, subject=subject, text=text,
                                 summary=summary or subject)
            except WikiBotError as exc:
                in_flight = False
                if out is not None and exc.reason != OUTCOME_UNKNOWN:
                    _append(out, FAILED, name)
                say(f'Stopped at {i}/{len(names)} ({name}): {exc}. {_hint(exc, channel)}')
                return False
            in_flight = False
            if out is not None:
                _append(out, status, name)
            say(f'{i}/{len(names)} {status}: {name}')
            # A talk page that keeps the bot out was only read, not edited: no wait.
            if i < len(names) and status != NOBOTS:
                sleep(interval)
        return True
    except BaseException:
        if in_flight:
            say('Interrupted during a send: that person may or may not have got it; the '
                'next run skips them, so check by hand.')
        say('Interrupted. Run the same command again to continue.')
        raise
    finally:
        if out is not None:
            out.close()


def _credentials() -> BotCredentials:
    user = os.environ.get('WIKI_USER') or input('Bot password name (Account@label): ').strip()
    password = os.environ.get('WIKI_PASS') or getpass.getpass('Bot password: ')
    return BotCredentials(user, password)


def _login(wiki: str, credentials: BotCredentials,
           channel: str = MAIL) -> WikiBotClient | None:
    client = WikiBotClient(wiki, credentials=credentials, user_agent=USER_AGENT)
    try:
        client.login()
    except WikiBotError as exc:
        client.close()
        print(f'Login failed: {exc}. {_hint(exc, channel)}')
        return None
    return client


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or '').split('\n\n')[0])
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument('--csv', help='the updates download (CSV), as downloaded')
    target.add_argument('--to', metavar='USERNAME',
                        help='send one test mail to this account (talk: post one section on '
                             'its talk page)')
    p.add_argument('--channel', choices=(MAIL, TALK), default=MAIL,
                   help='mail: wiki-mail to agreed_to_wiki_mail = yes (default); talk: a new '
                        'section on the talk page of agreed_to_talk_page = yes')
    p.add_argument('--message', required=True,
                   help='UTF-8 file with the body: plain text for mail, wikitext for talk')
    p.add_argument('--subject', required=True, help='mail subject, or talk-page section heading')
    p.add_argument('--summary', help='talk only: the edit summary (default: the subject)')
    p.add_argument('--wiki', default='nlwiki', choices=sorted(WIKI_HOSTS))
    p.add_argument('--interval', type=float,
                   help='seconds between two sends (mail: default 60, at least 5; talk: '
                        "default and least the wiki's talk-page interval)")
    p.add_argument('--send', action='store_true')
    p.add_argument('--check-login', action='store_true',
                   help='in a dry run, also log in to check the bot password')
    p.add_argument('--skip-finished', action='store_true',
                   help='for a mail about voting: leave out people with no statements left')
    p.add_argument('--new-message', action='store_true',
                   help='send although mails with another message already went out')
    a = p.parse_args(argv)
    talk = a.channel == TALK

    if talk:
        # The tool cannot tell whether the bot has its flag on this wiki: always the slower
        # interval for a bot without approval.
        least = reminder_wikis.talk_edit_interval(a.wiki, approved={})
        interval = least if a.interval is None else a.interval
    else:
        least = MIN_INTERVAL
        interval = 60.0 if a.interval is None else a.interval
    if interval < least:
        print(f'--interval must be at least {least:g} seconds.')
        return 2
    if a.summary is not None and not talk:
        print('--summary is for --channel talk; a mail has no edit summary.')
        return 2
    try:
        text = Path(a.message).read_text(encoding='utf-8').strip()
    except UnicodeDecodeError:
        print('The message file is not plain UTF-8 text. Save it as plain text (not RTF).')
        return 2
    subject = a.subject.strip()
    summary = (a.summary or '').strip() or subject
    if not text or not subject:
        print('The subject and the message may not be empty.')
        return 2

    noun, verb = ('post', 'post') if talk else ('mail', 'mail')
    again = 'get a post again' if talk else 'be mailed again'
    log: Path | None = None
    unknown: set[str] = set()
    if a.to is not None:
        if not a.to.strip():
            print('--to needs a username.')
            return 2
        if a.skip_finished:
            print('--skip-finished needs --csv.')
            return 2
        todo = [a.to.strip()]
        heading = ('Test post on one talk page; nothing is logged.' if talk
                   else 'Test mail to one account; nothing is logged.')
    else:
        try:
            consultation, names, finished, errors = read_list(a.csv, a.skip_finished,
                                                              a.channel)
            log = log_path(a.csv, consultation, subject, text, a.channel)
            done, unknown = read_log(log)
        except (BadFile, BadLog) as exc:
            print(exc)
            return 2
        todo = [name for name in names if name not in done]
        heading = (f'Consultation: {consultation}\nLog: {log}\n'
                   f'{len(todo)} to {verb} ({len(names) - len(todo)} already in the log), '
                   f'one per {interval:g} s, about {int(len(todo) * interval // 60)} min.')
        if a.skip_finished:
            heading += f'\n{finished} skipped: no statements left.'
            if errors:
                heading += (f'\n{errors} in the list have "{LEFT_ERROR}" for statements '
                            'left: the download could not look up their number. They '
                            f'are {verb}ed.')

    if talk:
        print(f'Wiki: {WIKI_HOSTS[a.wiki]}\nSection heading: {subject}\nEdit summary: '
              f'{summary}\n---\n{text} ~~~~\n---\n{heading}')
        print('The message is wikitext: [[links]] and {{templates}} work. Talk pages that '
              'keep the bot out ({{nobots}}, or the opt-out category) are skipped.')
    else:
        print(f'Wiki: {WIKI_HOSTS[a.wiki]}\nSubject: {subject}\n---\n{text}\n---\n{heading}')
        if _WIKITEXT.search(text):
            print("Note: wiki-mail is plain text; [[links]], {{templates}} and ''italics'' "
                  'arrive as typed.')
    if unknown:
        print(f'{len(unknown)} earlier send(s) have no outcome in the log: check by hand '
              f'whether those people got the {noun}. They are not {verb}ed again.')
    earlier = sent_by_other_logs(log) if log is not None else 0
    if earlier:
        print(f'{earlier} {noun}(s) for this consultation already went out with another '
              f'subject or message. A changed message starts a new log, so those people '
              f'would {again}. Add --new-message if that is what you want.')
    if not a.send:
        if a.check_login:
            credentials = _credentials()
            client = _login(a.wiki, credentials, a.channel)
            if client is None:
                return 1
            client.close()
            right = 'to edit' if talk else 'to send mail'
            print(f'Login OK: the {noun} would come from {credentials.account} '
                  f'(the right {right} is not checked).')
        print('Dry run: nothing sent. Add --send to send.')
        return 0
    if earlier and not a.new_message:
        return 2
    if not todo:
        return 0
    credentials = _credentials()
    if talk:
        print(f'\nAbout to post, as {credentials.account} on {WIKI_HOSTS[a.wiki]}:\n'
              f'Section heading: {subject}\nEdit summary: {summary}\n---\n{text} ~~~~\n---\n'
              f'Talk pages: {len(todo)}')
        prompt = (f'Type SEND to post on {len(todo)} talk page(s) as {credentials.account}: ')
    else:
        print(f'\nAbout to send, from {credentials.account} on {WIKI_HOSTS[a.wiki]}:\n'
              f'Subject: {subject}\n---\n{text}\n---\nRecipients: {len(todo)}')
        prompt = f'Type SEND to mail {len(todo)} account(s) from {credentials.account}: '
    if input(prompt).strip() != 'SEND':
        print('Not sent.')
        return 1
    client = _login(a.wiki, credentials, a.channel)
    if client is None:
        return 1
    with client:
        finished = send_all(client, todo, subject=subject, text=text, log=log,
                            interval=interval, channel=a.channel, summary=summary,
                            sleep=time.sleep)
    print('Done.' if finished else 'Not finished.')
    return 0 if finished else 1


if __name__ == '__main__':
    sys.exit(main())
