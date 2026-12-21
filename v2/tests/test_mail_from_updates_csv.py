"""The personal updates mailer (v2/tools/mail_from_updates_csv.py)."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from services import reminder_wikis
from services.updates_download import CSV_COLUMNS, LEFT_ERROR, Agreed, _csv
from services.wiki_bot import (
    API_ERROR,
    BLOCKED,
    NOT_EMAILABLE,
    OUTCOME_UNKNOWN,
    THROTTLED,
    WikiBotError,
)
from tools import mail_from_updates_csv as mailer

MADE = datetime(2026, 12, 15, 9, 0)


def download(tmp_path, people, slug='nl-test', name='who.csv'):
    """A file exactly as the platform's download writes it."""
    path = tmp_path / name
    path.write_bytes(_csv(SimpleNamespace(slug=slug, title="Test consultation"), people, MADE))
    return path


def agreed(name, email=True, talk=False, left=None):
    return Agreed(name, email, talk, left)


class FakeClient:
    def __init__(self, fail=None):
        self.sent = []
        self.fail = fail or {}

    def send_email(self, username, *, subject, text):
        if username in self.fail:
            raise self.fail[username]
        self.sent.append(username)


def run(client, names, log):
    return mailer.send_all(client, names, subject='S', text='T', log=log, interval=60,
                           sleep=lambda s: None, say=lambda m: None)


def test_its_header_is_the_downloads_header():
    assert mailer.EXPECTED_COLUMNS == CSV_COLUMNS
    assert mailer.LEFT_ERROR == LEFT_ERROR


def test_only_people_who_agreed_to_wiki_mail_are_mailed(tmp_path):
    path = download(tmp_path, [agreed('Anna'), agreed('Bob', email=False, talk=True),
                               agreed('Cees')])
    assert mailer.read_list(path) == ('nl-test', ['Anna', 'Cees'], 0, 0)


@pytest.mark.parametrize('name', ['=Eq', '+Plus', '-Min', '@At', "'Quote", 'Plain', 'Zoë'])
def test_the_spreadsheet_guard_is_undone(tmp_path, name):
    assert mailer.read_list(download(tmp_path, [agreed(name)]))[1] == [name]


def test_a_file_re_saved_by_a_spreadsheet_is_refused(tmp_path):
    path = tmp_path / 'who.csv'
    path.write_text(','.join(CSV_COLUMNS) + '\n=Eq,yes,no,nl-test,t,,T\n', encoding='utf-8')
    with pytest.raises(mailer.BadFile):
        mailer.read_list(path)


def test_a_file_that_is_no_updates_download_is_refused(tmp_path):
    path = tmp_path / 'who.csv'
    path.write_text('username,email\nAnna,yes\n', encoding='utf-8')
    with pytest.raises(mailer.BadFile):
        mailer.read_list(path)


def test_people_with_no_statements_left_are_skipped_only_when_asked(tmp_path):
    path = download(tmp_path, [agreed('Anna', left=0), agreed('Bob', left=3),
                               agreed('Cees'),                      # no phase open: mailed
                               agreed('Dirk', email=False, talk=True, left=0),
                               agreed('Eva', left=LEFT_ERROR),      # not looked up: mailed
                               agreed('Fien', email=False, talk=True, left=LEFT_ERROR)])
    # Not asked: a mail that is not about voting goes to everyone.
    assert mailer.read_list(path) == ('nl-test', ['Anna', 'Bob', 'Cees', 'Eva'], 0, 0)
    assert mailer.read_list(path, skip_finished=True) == (
        'nl-test', ['Bob', 'Cees', 'Eva'], 1, 1)


@pytest.mark.parametrize('skip_finished', [False, True])
@pytest.mark.parametrize('header', [
    CSV_COLUMNS[:5],                       # a download from before the count (#689)
    CSV_COLUMNS[:6],                       # a download from before the short title (#688)
    CSV_COLUMNS + ('extra',), CSV_COLUMNS[:4], CSV_COLUMNS[:5] + ('left',)])
def test_any_other_header_is_refused(tmp_path, header, skip_finished):
    path = tmp_path / 'who.csv'
    path.write_text(','.join(header) + '\nAnna,yes,no,nl-test,t,\n', encoding='utf-8')
    with pytest.raises(mailer.BadFile):
        mailer.read_list(path, skip_finished=skip_finished)


@pytest.mark.parametrize('cell', ['none', '-1', '0.0', ' 0'])
def test_a_count_that_is_no_whole_number_is_refused_when_skipping(tmp_path, cell):
    path = tmp_path / 'who.csv'
    path.write_text(','.join(CSV_COLUMNS) + f'\nAnna,yes,no,nl-test,t,{cell},T\n',
                    encoding='utf-8')
    with pytest.raises(mailer.BadFile):
        mailer.read_list(path, skip_finished=True)


def test_a_file_that_mixes_consultations_is_refused(tmp_path):
    path = tmp_path / 'who.csv'
    path.write_text(','.join(CSV_COLUMNS) + '\nA,yes,no,one,t,,T\nB,yes,no,two,t,,T\n',
                    encoding='utf-8')
    with pytest.raises(mailer.BadFile):
        mailer.read_list(path)


def test_a_fresh_download_of_the_same_list_shares_the_log_and_a_new_message_does_not(tmp_path):
    first = download(tmp_path, [agreed('Anna')], name='who.csv')
    second = download(tmp_path, [agreed('Anna')], name='who (1).csv')
    assert mailer.log_path(first, 'nl-test', 'S', 'T') == mailer.log_path(second, 'nl-test',
                                                                           'S', 'T')
    assert mailer.log_path(first, 'nl-test', 'S', 'T') != mailer.log_path(first, 'nl-test',
                                                                           'S', 'T2')


def test_a_second_run_skips_everyone_in_the_log(tmp_path):
    log = tmp_path / 'l'
    assert run(FakeClient(fail={'Bob': WikiBotError(THROTTLED, 'ratelimited')}),
               ['Anna', 'Bob', 'Cees'], log) is False
    done, _ = mailer.read_log(log)
    client = FakeClient()
    assert run(client, [n for n in ['Anna', 'Bob', 'Cees'] if n not in done], log)
    assert client.sent == ['Bob', 'Cees']


def test_an_account_without_wiki_mail_is_logged_and_skipped(tmp_path):
    log = tmp_path / 'l'
    client = FakeClient(fail={'Bob': WikiBotError(NOT_EMAILABLE, 'nowikiemail')})
    assert run(client, ['Anna', 'Bob', 'Cees'], log) is True
    assert client.sent == ['Anna', 'Cees']
    assert mailer.read_log(log) == ({'Anna', 'Bob', 'Cees'}, set())


@pytest.mark.parametrize('reason', [THROTTLED, API_ERROR, BLOCKED, 'lagged'])
def test_a_refused_mail_stops_and_the_next_run_tries_that_person_again(tmp_path, reason):
    log = tmp_path / 'l'
    assert run(FakeClient(fail={'Bob': WikiBotError(reason, 'x')}), ['Anna', 'Bob'], log) is False
    assert mailer.read_log(log) == ({'Anna'}, set())
    client = FakeClient()
    run(client, ['Bob'], log)
    assert client.sent == ['Bob'] and mailer.read_log(log) == ({'Anna', 'Bob'}, set())


def test_a_blocked_bot_is_told_to_ask_an_administrator():
    assert 'administrator' in mailer._hint(WikiBotError(BLOCKED, 'blockedfrommail'))


def test_an_unknown_outcome_stops_and_that_person_is_not_mailed_again(tmp_path):
    log = tmp_path / 'l'
    client = FakeClient(fail={'Bob': WikiBotError(OUTCOME_UNKNOWN, 'timeout')})
    assert run(client, ['Anna', 'Bob', 'Cees'], log) is False
    assert mailer.read_log(log) == ({'Anna', 'Bob'}, {'Bob'})


@pytest.mark.parametrize('error', [KeyboardInterrupt(), AttributeError('no dict')])
def test_an_interrupted_send_is_logged_as_an_attempt_and_raised(tmp_path, error):
    log = tmp_path / 'l'
    with pytest.raises(type(error)):
        run(FakeClient(fail={'Bob': error}), ['Anna', 'Bob', 'Cees'], log)
    assert mailer.read_log(log) == ({'Anna', 'Bob'}, {'Bob'})


def test_a_log_cut_off_mid_line_does_not_swallow_the_next_entry(tmp_path):
    log = tmp_path / 'l'
    log.write_text('attempt\tAnna\nsent\tAn', encoding='utf-8')
    run(FakeClient(), ['Bob'], log)
    done, unknown = mailer.read_log(log)
    assert 'Bob' in done and 'Anna' in unknown and 'Bob' not in unknown


def test_a_log_line_this_script_did_not_write_is_refused(tmp_path):
    log = tmp_path / 'l'
    log.write_text('sentAnna\n', encoding='utf-8')
    with pytest.raises(mailer.BadLog):
        mailer.read_log(log)


def test_ctrl_c_while_waiting_does_not_say_a_send_was_cut_off(tmp_path):
    said = []

    def sleep(seconds):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        mailer.send_all(FakeClient(), ['A', 'B'], subject='S', text='T', log=tmp_path / 'l',
                        interval=60, sleep=sleep, say=said.append)
    assert not any('may or may not' in line for line in said)
    assert mailer.read_log(tmp_path / 'l') == ({'A'}, set())


def test_it_waits_between_mails_but_not_after_the_last(tmp_path):
    waits = []
    mailer.send_all(FakeClient(), ['A', 'B', 'C'], subject='S', text='T', log=tmp_path / 'l',
                    interval=60, sleep=waits.append, say=lambda m: None)
    assert waits == [60, 60]


@pytest.fixture
def message(tmp_path):
    path = tmp_path / 'm.txt'
    path.write_text('Hallo', encoding='utf-8')
    return path


@pytest.fixture
def no_wiki(monkeypatch):
    monkeypatch.delenv('WIKI_USER', raising=False)
    monkeypatch.delenv('WIKI_PASS', raising=False)
    monkeypatch.setattr(mailer, 'WikiBotClient', lambda *a, **k: pytest.fail('no client'))


def test_a_dry_run_sends_nothing_needs_no_password_and_prints_no_names(tmp_path, message,
                                                                       no_wiki, capsys):
    path = download(tmp_path, [agreed('Anna')])
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S']) == 0
    out = capsys.readouterr().out
    assert '1 to mail' in out and 'Anna' not in out


def test_a_dry_run_says_how_many_it_skipped(tmp_path, message, no_wiki, capsys):
    path = download(tmp_path, [agreed('Anna', left=0), agreed('Bob', left=0),
                               agreed('Cees', left=4)])
    args = ['--csv', str(path), '--message', str(message), '--subject', 'S']
    assert mailer.main(args) == 0
    out = capsys.readouterr().out
    assert '3 to mail' in out and 'skipped' not in out
    assert mailer.main(args + ['--skip-finished']) == 0
    out = capsys.readouterr().out
    assert '1 to mail' in out and '2 skipped' in out and 'Anna' not in out
    assert LEFT_ERROR not in out


def test_a_dry_run_says_how_many_are_mailed_without_a_number(tmp_path, message, no_wiki,
                                                              capsys):
    path = download(tmp_path, [agreed('Anna', left=LEFT_ERROR), agreed('Bob', left=0),
                               agreed('Cees', left=LEFT_ERROR), agreed('Dirk', left=2)])
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--skip-finished']) == 0
    out = capsys.readouterr().out
    assert '3 to mail' in out and f'2 in the list have "{LEFT_ERROR}"' in out
    assert 'Anna' not in out


def test_skipping_needs_a_list(message, no_wiki):
    assert mailer.main(['--to', 'Me', '--message', str(message), '--subject', 'S',
                        '--skip-finished']) == 2


def test_a_dry_run_logs_in_only_when_asked(tmp_path, message, no_wiki):
    path = download(tmp_path, [agreed('Anna')])
    os_env = {'WIKI_USER': 'Protobot@run', 'WIKI_PASS': 'pw'}
    with pytest.MonkeyPatch.context() as mp:
        for key, value in os_env.items():
            mp.setenv(key, value)
        assert mailer.main(['--csv', str(path), '--message', str(message), '--subject',
                            'S']) == 0


def test_a_blank_test_address_is_refused(message, no_wiki):
    assert mailer.main(['--to', '  ', '--message', str(message), '--subject', 'S']) == 2


def test_too_short_an_interval_is_refused(tmp_path, message, no_wiki):
    path = download(tmp_path, [agreed('Anna')])
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--interval', '0']) == 2


class LoggedInClient(FakeClient):
    def login(self):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def sending(monkeypatch, client, answer='SEND'):
    monkeypatch.setenv('WIKI_USER', 'Protobot@run')
    monkeypatch.setenv('WIKI_PASS', 'pw')
    monkeypatch.setattr(mailer, 'WikiBotClient', lambda *a, **k: client)
    monkeypatch.setattr('builtins.input', lambda prompt='': answer)
    monkeypatch.setattr(mailer.time, 'sleep', lambda s: None)


def test_send_mails_everyone_who_agreed_after_typing_send(tmp_path, message, monkeypatch):
    path = download(tmp_path, [agreed('Anna'), agreed('Bob', email=False), agreed('Cees')])
    client = LoggedInClient()
    sending(monkeypatch, client)
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--send']) == 0
    assert client.sent == ['Anna', 'Cees']
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--send']) == 0
    assert client.sent == ['Anna', 'Cees']


def test_nothing_is_sent_without_typing_send(tmp_path, message, monkeypatch):
    path = download(tmp_path, [agreed('Anna')])
    client = LoggedInClient()
    sending(monkeypatch, client, answer='yes')
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--send']) == 1
    assert client.sent == []


def test_a_test_mail_goes_to_one_account_and_writes_no_log(tmp_path, message, monkeypatch):
    client = LoggedInClient()
    sending(monkeypatch, client)
    monkeypatch.chdir(tmp_path)
    assert mailer.main(['--to', 'Me', '--message', str(message), '--subject', 'S',
                        '--send']) == 0
    assert client.sent == ['Me']
    assert not list(tmp_path.glob('updates-mail-*.log'))


def test_a_changed_message_after_mails_went_out_needs_new_message(tmp_path, monkeypatch):
    path = download(tmp_path, [agreed('Anna'), agreed('Bob')])
    first, second = tmp_path / 'm1.txt', tmp_path / 'm2.txt'
    first.write_text('Hallo', encoding='utf-8')
    second.write_text('Hallo, met typo verbeterd', encoding='utf-8')
    client = LoggedInClient()
    sending(monkeypatch, client)
    args = ['--csv', str(path), '--subject', 'S', '--send']
    assert mailer.main(args + ['--message', str(first)]) == 0
    assert mailer.main(args + ['--message', str(second)]) == 2
    assert client.sent == ['Anna', 'Bob']
    assert mailer.main(args + ['--message', str(second), '--new-message']) == 0
    assert client.sent == ['Anna', 'Bob', 'Anna', 'Bob']


def test_another_consultation_s_log_does_not_count(tmp_path):
    log = mailer.log_path(tmp_path / 'who.csv', 'nl-test', 'S', 'T')
    (tmp_path / 'updates-mail-nl-test-2-0123456789.log').write_text('sent\tAnna\n')
    assert mailer.sent_by_other_logs(log) == 0


def test_a_send_shows_the_mail_and_count_before_send_and_names_while_sending(
        tmp_path, message, monkeypatch, capsys):
    path = download(tmp_path, [agreed('Anna'), agreed('Cees')])
    sending(monkeypatch, LoggedInClient())
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'Onderwerp',
                        '--send']) == 0
    out = capsys.readouterr().out
    summary = out[out.index('About to send'):]
    assert 'Subject: Onderwerp' in summary and 'Hallo' in summary and 'Recipients: 2' in summary
    assert '1/2 sent: Anna' in out and '2/2 sent: Cees' in out


@pytest.mark.parametrize('header,column', [
    (CSV_COLUMNS[:5], 'statements_left'), (CSV_COLUMNS[:6], 'short_title')])
def test_an_older_download_is_refused_with_what_to_do(tmp_path, header, column):
    path = tmp_path / 'who.csv'
    path.write_text(','.join(header) + '\n', encoding='utf-8')
    with pytest.raises(mailer.BadFile, match=f'before the {column} column: download'):
        mailer.read_list(path)


# -- --channel talk ----------------------------------------------------------------------

class FakeTalkClient(LoggedInClient):
    """Posts sections; ``nobots`` keeps the bot out, ``opted_out`` is in the category."""

    def __init__(self, nobots=(), opted_out=(), fail=None):
        super().__init__(fail)
        self.nobots, self.opted_out = set(nobots), set(opted_out)
        self.posts = []

    def send_email(self, username, *, subject, text):
        pytest.fail('a talk run sends no mail')

    def talk_page_allows_bot(self, username):
        return username not in self.nobots

    def talk_page_opted_out(self, username):
        return username in self.opted_out

    def post_talk_section(self, username, *, title, text, summary):
        if username in self.fail:
            raise self.fail[username]
        self.posts.append((username, title, text, summary))
        return 1


def talk_args(path, message, *extra):
    return ['--channel', 'talk', '--csv', str(path), '--message', str(message),
            '--subject', 'S', *extra]


def test_talk_takes_the_people_who_agreed_to_a_talk_page_post(tmp_path):
    path = download(tmp_path, [agreed('Anna'), agreed('Bob', email=False, talk=True),
                               agreed('Cees', talk=True, left=0),
                               agreed('Dirk', email=False, talk=True, left=2)])
    assert mailer.read_list(path, channel='talk') == ('nl-test', ['Bob', 'Cees', 'Dirk'], 0, 0)
    assert mailer.read_list(path, True, 'talk') == ('nl-test', ['Bob', 'Dirk'], 1, 0)


def test_a_mail_run_and_a_talk_run_do_not_share_a_log(tmp_path):
    mail = mailer.log_path(tmp_path / 'who.csv', 'nl-test', 'S', 'T')
    talk = mailer.log_path(tmp_path / 'who.csv', 'nl-test', 'S', 'T', 'talk')
    assert mail != talk
    talk.write_text('sent\tAnna\n', encoding='utf-8')
    assert mailer.sent_by_other_logs(mail) == 0


def test_a_talk_post_is_signed_and_a_page_that_keeps_the_bot_out_is_skipped(tmp_path):
    log, waits = tmp_path / 'l', []
    client = FakeTalkClient(nobots={'Bob'}, opted_out={'Cees'})
    assert mailer.send_all(client, ['Anna', 'Bob', 'Cees', 'Dirk'], subject='S', text='T',
                           log=log, interval=10, channel='talk', summary='Sum',
                           sleep=waits.append, say=lambda m: None)
    assert client.posts == [('Anna', 'S', 'T ~~~~', 'Sum'), ('Dirk', 'S', 'T ~~~~', 'Sum')]
    assert mailer.read_log(log) == ({'Anna', 'Bob', 'Cees', 'Dirk'}, set())
    assert 'nobots\tBob' in log.read_text(encoding='utf-8')
    assert waits == [10]   # no wait after a page that was only read


@pytest.mark.parametrize('reason', [THROTTLED, API_ERROR, BLOCKED])
def test_a_refused_talk_post_stops_and_the_next_run_tries_again(tmp_path, reason):
    log = tmp_path / 'l'
    client = FakeTalkClient(fail={'Bob': WikiBotError(reason, 'x')})
    assert mailer.send_all(client, ['Anna', 'Bob'], subject='S', text='T', log=log,
                           interval=10, channel='talk', sleep=lambda s: None,
                           say=lambda m: None) is False
    assert mailer.read_log(log) == ({'Anna'}, set())


def test_talk_posts_after_typing_send_and_resumes(tmp_path, message, monkeypatch):
    path = download(tmp_path, [agreed('Anna'), agreed('Bob', email=False, talk=True),
                               agreed('Cees', talk=True)])
    client = FakeTalkClient()
    sending(monkeypatch, client)
    assert mailer.main(talk_args(path, message, '--send')) == 0
    assert [post[0] for post in client.posts] == ['Bob', 'Cees']
    assert client.posts[0][3] == 'S'   # the summary defaults to the subject
    assert list(tmp_path.glob('updates-talk-nl-test-*.log'))
    assert not list(tmp_path.glob('updates-mail-*.log'))
    assert mailer.main(talk_args(path, message, '--send')) == 0
    assert len(client.posts) == 2


def test_a_talk_summary_is_passed_on(tmp_path, message, monkeypatch):
    path = download(tmp_path, [agreed('Bob', talk=True)])
    client = FakeTalkClient()
    sending(monkeypatch, client)
    assert mailer.main(talk_args(path, message, '--summary', 'Sum', '--send')) == 0
    assert client.posts[0][3] == 'Sum'


def test_a_test_post_goes_to_one_talk_page_and_writes_no_log(tmp_path, message, monkeypatch):
    client = FakeTalkClient()
    sending(monkeypatch, client)
    monkeypatch.chdir(tmp_path)
    assert mailer.main(['--channel', 'talk', '--to', 'Me', '--message', str(message),
                        '--subject', 'S', '--send']) == 0
    assert [post[0] for post in client.posts] == ['Me']
    assert not list(tmp_path.glob('updates-*.log'))


def test_talk_is_never_faster_than_the_wikis_interval(tmp_path, message, monkeypatch):
    path = download(tmp_path, [agreed('Bob', talk=True), agreed('Cees', talk=True)])
    least = reminder_wikis.talk_edit_interval('nlwiki', approved={})
    sending(monkeypatch, FakeTalkClient())
    waits = []
    monkeypatch.setattr(mailer.time, 'sleep', waits.append)
    assert mailer.main(talk_args(path, message, '--interval', str(least - 1), '--send')) == 2
    assert mailer.main(talk_args(path, message, '--send')) == 0
    assert waits == [least]


def test_a_summary_needs_the_talk_channel(tmp_path, message, no_wiki):
    path = download(tmp_path, [agreed('Anna')])
    assert mailer.main(['--csv', str(path), '--message', str(message), '--subject', 'S',
                        '--summary', 'Sum']) == 2
