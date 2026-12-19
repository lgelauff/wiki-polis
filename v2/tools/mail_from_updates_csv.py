#!/usr/bin/env python3
"""Mail the people in an updates download personally, from your own computer.

The organizer downloads "who agreed to updates" for a consultation (the CSV of #323) and
runs this on their own machine. The mail still comes from the Proto bot account, not from
the organizer's own account: it logs in with the bot's bot password. Logging in and sending
go through the platform's own wiki client (services/wiki_bot.py), so a mail sent from here
leaves the wiki exactly as one the platform sends: the same API calls, the same retry on a
busy wiki, the same reason codes. What this adds is only what a personal run needs:

- only rows with agreed_to_wiki_mail = yes are mailed, each username once;
- --skip-finished, for a mail about voting, leaves out people with no statements left
  (statements_left = 0 in the download); without it everyone is mailed. Someone whose
  number the download could not look up (statements_left = error) is mailed;
- a dry run unless --send, and then it asks you to type SEND;
- --to USERNAME sends one test mail to that account only, and needs no CSV;
- one mail per --interval seconds (default 60, at least 5);
- a log next to the CSV, named after the consultation and the message, so a fresh download
  of the same list resumes where the last run stopped, and a different message starts over.

Each send is written to the log before it starts ("attempt") and after it ends. A person
with an attempt and no outcome (the run was interrupted mid-send, or the wiki did not
answer) is not mailed again: check by hand whether they got it. An account that cannot
receive wiki-mail is logged as not_emailable and skipped. Any other failure is logged as
failed and stops the run; the next run tries that person again. Changing the message after
some mails went out would start a new log, so that needs --new-message.

Run it from a checkout of the repository, with Python 3.9+ and `requests`
(python3 -m pip install --user requests). Use a plain-text message file (UTF-8), not RTF.
Wiki-mail is plain text: [[links]] and {{templates}} arrive as typed. On a Mac, put
`caffeinate -i` in front of a long run so the laptop does not sleep.

    python3 v2/tools/mail_from_updates_csv.py --csv who.csv --message msg.txt --subject "..."
    python3 v2/tools/mail_from_updates_csv.py --to YourName --message msg.txt --subject "..." --send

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
    from services import MW_USER_AGENT
    from services.wiki_bot import (
        BLOCKED,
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
_STATUSES = {ATTEMPT, SENT, NOT_EMAILABLE, FAILED}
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


class BadFile(ValueError):
    """The CSV is not an updates download, or not as it was downloaded."""


class BadLog(ValueError):
    """The log has a line this script did not write."""


def unquote(value: str) -> str:
    """Undo the download's spreadsheet guard: it puts a quote before every name that starts
    with a formula character or a quote, so every cell that starts with a quote got one."""
    return value[1:] if value.startswith("'") else value


def read_list(path: str | Path,
              skip_finished: bool = False) -> tuple[str, list[str], int, int]:
    """The consultation, the usernames that agreed to wiki-mail, in file order, each once,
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
    agreed = [row for row in rows if row[1] == 'yes' and unquote(row[0])]
    finished = {unquote(row[0]) for row in agreed
                if skip_finished and row[5].isdigit() and int(row[5]) == 0}
    errors = {unquote(row[0]) for row in agreed if skip_finished and row[5] == LEFT_ERROR}
    names = dict.fromkeys(unquote(row[0]) for row in agreed)
    return (consultation, [name for name in names if name not in finished], len(finished),
            len(errors - finished))


def log_path(csv_path: str | Path, consultation: str, subject: str, text: str) -> Path:
    """The log for this consultation and this message, next to the CSV. The download's own
    name changes with every download; this one does not."""
    digest = hashlib.sha256(f'{subject}\n{text}'.encode()).hexdigest()[:10]
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', consultation).strip('-') or 'consultation'
    return Path(csv_path).resolve().parent / f'updates-mail-{slug}-{digest}.log'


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
    """Mails already sent for this consultation under another message (another log)."""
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


def _hint(exc: WikiBotError) -> str:
    if exc.reason == THROTTLED:
        return ('The wiki limits how many mails an account may send in a while (often per '
                'day). Run the same command again later; it continues where it stopped.')
    if exc.reason == BLOCKED:
        return 'The bot account is blocked from sending mail; ask a wiki administrator.'
    if exc.reason == OUTCOME_UNKNOWN:
        return ('The wiki did not answer: check by hand whether this person got the mail. '
                'The next run skips them.')
    return _HINTS.get(exc.code or '', 'Run the same command again later to continue.')


def send_all(client, names: list[str], *, subject: str, text: str, log: Path | None,
             interval: float, sleep: Callable[[float], None] = time.sleep,
             say: Callable[[str], None] = print) -> bool:
    """Mail each name. With a log, each send is logged before it starts and after it ends.
    False if the run stopped early."""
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
                client.send_email(name, subject=subject, text=text)
                status = SENT
            except WikiBotError as exc:
                in_flight = False
                if exc.reason != NOT_EMAILABLE:
                    if out is not None and exc.reason != OUTCOME_UNKNOWN:
                        _append(out, FAILED, name)
                    say(f'Stopped at {i}/{len(names)} ({name}): {exc}. {_hint(exc)}')
                    return False
                status = NOT_EMAILABLE
            in_flight = False
            if out is not None:
                _append(out, status, name)
            say(f'{i}/{len(names)} {status}: {name}')
            if i < len(names):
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


def _login(wiki: str, credentials: BotCredentials) -> WikiBotClient | None:
    client = WikiBotClient(wiki, credentials=credentials, user_agent=USER_AGENT)
    try:
        client.login()
    except WikiBotError as exc:
        client.close()
        print(f'Login failed: {exc}. {_hint(exc)}')
        return None
    return client


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or '').split('\n\n')[0])
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument('--csv', help='the updates download (CSV), as downloaded')
    target.add_argument('--to', metavar='USERNAME', help='send one test mail to this account')
    p.add_argument('--message', required=True, help='plain-text UTF-8 file with the mail body')
    p.add_argument('--subject', required=True)
    p.add_argument('--wiki', default='nlwiki', choices=sorted(WIKI_HOSTS))
    p.add_argument('--interval', type=float, default=60)
    p.add_argument('--send', action='store_true')
    p.add_argument('--check-login', action='store_true',
                   help='in a dry run, also log in to check the bot password')
    p.add_argument('--skip-finished', action='store_true',
                   help='for a mail about voting: leave out people with no statements left')
    p.add_argument('--new-message', action='store_true',
                   help='send although mails with another message already went out')
    a = p.parse_args(argv)

    if a.interval < MIN_INTERVAL:
        print(f'--interval must be at least {MIN_INTERVAL:g} seconds.')
        return 2
    try:
        text = Path(a.message).read_text(encoding='utf-8').strip()
    except UnicodeDecodeError:
        print('The message file is not plain UTF-8 text. Save it as plain text (not RTF).')
        return 2
    subject = a.subject.strip()
    if not text or not subject:
        print('The subject and the message may not be empty.')
        return 2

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
        heading = 'Test mail to one account; nothing is logged.'
    else:
        try:
            consultation, names, finished, errors = read_list(a.csv, a.skip_finished)
            log = log_path(a.csv, consultation, subject, text)
            done, unknown = read_log(log)
        except (BadFile, BadLog) as exc:
            print(exc)
            return 2
        todo = [name for name in names if name not in done]
        heading = (f'Consultation: {consultation}\nLog: {log}\n'
                   f'{len(todo)} to mail ({len(names) - len(todo)} already in the log), one '
                   f'per {a.interval:g} s, about {int(len(todo) * a.interval // 60)} min.')
        if a.skip_finished:
            heading += f'\n{finished} skipped: no statements left.'
            if errors:
                heading += (f'\n{errors} in the list have "{LEFT_ERROR}" for statements '
                            'left: the download could not look up their number. They '
                            'are mailed.')

    print(f'Wiki: {WIKI_HOSTS[a.wiki]}\nSubject: {subject}\n---\n{text}\n---\n{heading}')
    if _WIKITEXT.search(text):
        print("Note: wiki-mail is plain text; [[links]], {{templates}} and ''italics'' "
              'arrive as typed.')
    if unknown:
        print(f'{len(unknown)} earlier send(s) have no outcome in the log: check by hand '
              'whether those people got the mail. They are not mailed again.')
    earlier = sent_by_other_logs(log) if log is not None else 0
    if earlier:
        print(f'{earlier} mail(s) for this consultation already went out with another subject '
              'or message. A changed message starts a new log, so those people would be '
              'mailed again. Add --new-message if that is what you want.')
    if not a.send:
        if a.check_login:
            credentials = _credentials()
            client = _login(a.wiki, credentials)
            if client is None:
                return 1
            client.close()
            print(f'Login OK: the mail would come from {credentials.account} '
                  '(the right to send mail is not checked).')
        print('Dry run: nothing sent. Add --send to send.')
        return 0
    if earlier and not a.new_message:
        return 2
    if not todo:
        return 0
    credentials = _credentials()
    print(f'\nAbout to send, from {credentials.account} on {WIKI_HOSTS[a.wiki]}:\n'
          f'Subject: {subject}\n---\n{text}\n---\nRecipients: {len(todo)}')
    if input(f'Type SEND to mail {len(todo)} account(s) from {credentials.account}: '
             ).strip() != 'SEND':
        print('Not sent.')
        return 1
    client = _login(a.wiki, credentials)
    if client is None:
        return 1
    with client:
        finished = send_all(client, todo, subject=subject, text=text, log=log,
                            interval=a.interval)
    print('Done.' if finished else 'Not finished.')
    return 0 if finished else 1


if __name__ == '__main__':
    sys.exit(main())
