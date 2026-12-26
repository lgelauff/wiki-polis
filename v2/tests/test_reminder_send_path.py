"""Reminder texts and the real sender, against a fake wiki (#577). No network."""

import ast
import json
import os
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import i18n

from services.reminder_batch import Outcome
from services.reminder_messages import CONTACT_URL, MessageSettings, build_email, build_talk
from services.reminder_sender import LiveSender
from services.reminders import PHASE_CLOSING, PHASE_OPENED, REMINDER_TYPES, RESULTS, UNANSWERED
from services.wiki_bot import (
    API_ERROR, BLOCKED, LAGGED, NOT_EMAILABLE, OUTCOME_UNKNOWN, WikiBotClient, WikiBotError,
)
from tests.test_wiki_bot import FakeSession

SETTINGS = MessageSettings(base_url='https://proto.example/', unanswered_threshold=5)
EN = json.loads((Path(__file__).parents[1] / 'i18n' / 'en.json').read_text(encoding='utf-8'))


_ids = iter(range(1, 10_000))


def _conv(title='Library hours', slug='library-hours', named=False, language='en', id=None):
    return SimpleNamespace(id=id or next(_ids), title=title, slug=slug, language=language,
                           reminder_talk_names_consultation=named)


def _rem(kind=PHASE_OPENED, phase='submission', conversation=None, **conv):
    return SimpleNamespace(reminder_type=kind, phase_key='' if kind == RESULTS else phase,
                           send_day=date(2026, 11, 2), conversation=conversation or _conv(**conv))


# ── Texts ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('kind', REMINDER_TYPES)
def test_every_type_has_a_mail_and_a_talk_text_with_no_missing_message(app, kind):
    for named in (True, False):
        for message in (build_email([_rem(kind, named=named)], SETTINGS),
                        build_talk([_rem(kind, named=named)], SETTINGS)):
            text = message.subject + message.body + message.summary
            assert '⧼' not in text and '$' not in text


def test_a_mail_names_the_consultation_links_to_it_and_ends_with_the_footer(app):
    message = build_email([_rem()], SETTINGS)
    assert 'Library hours' in message.subject
    assert 'https://proto.example/c/library-hours' in message.body
    assert i18n.resolve('phase-label-submission', 'en') in message.body   # the phase name, reused
    footer = i18n.resolve('reminder-mail-footer', 'en',
                          (1, CONTACT_URL, 'https://proto.example/reminders'))
    assert message.body.endswith(footer)                     # the footer key, not its wording
    assert 'run by' not in message.body                      # no operator is named
    assert message.body.rstrip().endswith(CONTACT_URL)       # the one contact link
    assert 'User_talk:Protowikibot' not in message.body


def test_the_footer_contact_link_comes_from_the_one_constant(app, monkeypatch):
    import services.reminder_messages as rm
    assert CONTACT_URL == 'https://meta.wikimedia.org/wiki/Talk:Proto'
    monkeypatch.setattr(rm, 'CONTACT_URL', 'https://contact.example/page')
    assert build_email([_rem()], SETTINGS).body.rstrip().endswith('https://contact.example/page')


def test_one_mail_combines_several_consultations(app):
    message = build_email([_rem(), _rem(RESULTS, title='Park plan', slug='park')], SETTINGS)
    assert message.subject.startswith('2 updates')
    assert 'Library hours' in message.body and 'Park plan' in message.body
    assert 'these consultations' in message.body


def test_a_talk_note_does_not_name_the_consultation_unless_its_setting_is_on(app):
    unnamed = build_talk([_rem(named=False)], SETTINGS)
    assert 'Library hours' not in unnamed.subject + unnamed.body
    assert '/c/library-hours' not in unnamed.body
    assert 'https://proto.example' in unnamed.body           # Proto's front page instead
    named = build_talk([_rem(named=True)], SETTINGS)
    assert 'Library hours' in named.body and '/c/library-hours' in named.body
    for note in (unnamed, named):
        assert 'User:' not in note.body and 'run by' not in note.body   # no operator is named


def test_a_mixed_talk_note_names_only_the_consultations_that_allow_it(app):
    message = build_talk([_rem(named=True), _rem(title='Secret', slug='secret', named=False)],
                         SETTINGS)
    assert 'Library hours' in message.body
    assert 'Secret' not in message.body and '/c/secret' not in message.body


@pytest.mark.parametrize('named', [True, False])
def test_every_reminder_points_to_the_settings_page_without_a_token(app, named):
    """The stop link (#576 part b): the same signed-in page for everyone."""
    link = 'https://proto.example/reminders'
    mail = build_email([_rem(named=named)], SETTINGS)
    talk = build_talk([_rem(named=named)], SETTINGS)
    for message in (mail, talk):
        assert link in message.body
        assert f'{link}?' not in message.body and f'{link}/' not in message.body
    footer = i18n.resolve('reminder-talk-footer-named' if named else
                          'reminder-talk-footer-unnamed', 'en', (1, link))
    assert talk.body.endswith(f"''{footer}''")
    if not named:
        assert 'library-hours' not in talk.body and 'Library hours' not in talk.body


def test_no_text_carries_a_vote_count_or_an_exact_number_of_open_items():
    # The bot's message texts; reminder-settings-* is the settings page, not a message.
    reminder_keys = [k for k in EN if k.startswith('reminder-')
                     and not k.startswith('reminder-settings-')]
    assert len(reminder_keys) == 24  # 20 reminder texts, 3 note texts and the optional operator.
    for key in reminder_keys:
        assert not re.search(r'\bvote', EN[key], re.I), key


def _last_round():
    # The line comes from the message key, so the test holds whatever the wording.
    return i18n.resolve('reminder-item-last-round', 'en')


@pytest.mark.parametrize('kind', [PHASE_OPENED, PHASE_CLOSING, UNANSWERED])
def test_reminders_for_informed_opinion_say_it_is_the_last_round(app, kind):
    rem = _rem(kind, phase='informed_voting', named=True)
    for message in (build_email([rem], SETTINGS), build_talk([rem], SETTINGS)):
        line = next(l for l in message.body.splitlines() if 'Library hours' in l)
        assert line.endswith(_last_round())


@pytest.mark.parametrize('phase', ['submission', 'argument_mapping'])
def test_reminders_for_earlier_rounds_do_not(app, phase):
    rem = _rem(PHASE_OPENED, phase=phase, named=True)
    for message in (build_email([rem], SETTINGS), build_talk([rem], SETTINGS)):
        assert _last_round() not in message.body


def test_a_talk_note_without_the_consultation_name_does_not_say_it_either(app):
    rem = _rem(PHASE_OPENED, phase='informed_voting', named=False)
    assert _last_round() not in build_talk([rem], SETTINGS).body


def test_a_results_reminder_does_not_say_it(app):
    assert _last_round() not in build_email([_rem(RESULTS)], SETTINGS).body


def test_an_unknown_type_is_refused(app):
    with pytest.raises(ValueError):
        build_email([_rem('newsletter')], SETTINGS)


# ── The real sender, against fakes ───────────────────────────────────────────

class FakeClient:
    def __init__(self, wiki, *, emailable=True, allows=True, opted_out=False, fail=None):
        self.wiki = wiki
        self.emailable, self.allows, self.opted_out, self.fail = emailable, allows, opted_out, fail
        self.sent, self.posts, self.closed = [], [], False
        self.mail_bodies = []

    def is_emailable(self, username):
        return bool(self.emailable)

    def mail_status(self, username):
        return self.emailable      # True, False, or None: the wiki knows no such account

    def talk_page_allows_bot(self, username):
        return self.allows

    def talk_page_opted_out(self, username):
        return self.opted_out

    def send_email(self, username, *, subject, text):
        if self.fail:
            raise self.fail
        self.sent.append((username, subject))
        self.mail_bodies.append(text)

    def post_talk_section(self, username, *, title, text, summary):
        if self.fail:
            raise self.fail
        self.posts.append((username, title, text))
        return 1

    def close(self):
        self.closed = True


def _sender(clients, **kw):
    made = []

    def client_for(wiki, channel):
        made.append((wiki, channel))
        return clients[(wiki, channel)]
    sender = LiveSender(client_for=client_for, messages=SETTINGS, **kw)
    return sender, made


PERSON = SimpleNamespace(participant=SimpleNamespace(mw_username='Tester'))


def _send(sender, channel, wiki='nlwiki'):
    return sender.send(channel=channel, wiki=wiki, participation=PERSON, reminders=[_rem()])


def test_all_outgoing_messages_keep_the_same_private_settings_link(app):
    local = FakeClient('nlwiki', emailable=False)
    fallback, talk = FakeClient('metawiki'), FakeClient('nlwiki')
    waits = []
    sender, _ = _sender({('nlwiki', 'email'): local, ('metawiki', 'email'): fallback,
                         ('nlwiki', 'talk'): talk}, sleep=waits.append, clock=lambda: 0)
    reminders = [_rem(named=True), _rem(RESULTS, title='Secret', slug='secret')]
    with sender:
        for channel in ('email', 'talk'):
            sender.send(channel=channel, wiki='nlwiki', participation=PERSON, reminders=reminders)
        sender.not_emailable_note(wiki='nlwiki', participation=PERSON)
    assert not local.sent and len(fallback.sent) == 1 and len(talk.posts) == 2
    assert waits == [10.0]
    for body in [*fallback.mail_bodies, *(post[2] for post in talk.posts)]:
        assert re.findall(r'https://proto[.]example/reminders\S*', body) == [
            'https://proto.example/reminders']
        assert PERSON.participant.mw_username not in body
    for _, _, text in talk.posts:
        assert 'Secret' not in text and '/c/secret' not in text


def test_mail_goes_from_the_consultations_wiki_when_it_can(app):
    nl = FakeClient('nlwiki')
    sender, _ = _sender({('nlwiki', 'email'): nl})
    assert _send(sender, 'email') == Outcome('sent', sent_via='nlwiki')
    assert nl.sent[0][0] == 'Tester'


def test_mail_falls_back_to_meta(app):
    nl, meta = FakeClient('nlwiki', emailable=False), FakeClient('metawiki')
    sender, _ = _sender({('nlwiki', 'email'): nl, ('metawiki', 'email'): meta})
    assert _send(sender, 'email') == Outcome('sent', sent_via='metawiki')
    assert nl.sent == [] and len(meta.sent) == 1


def test_mail_that_neither_wiki_can_deliver_is_not_emailable(app):
    sender, _ = _sender({('nlwiki', 'email'): FakeClient('nlwiki', emailable=False),
                         ('metawiki', 'email'): FakeClient('metawiki', emailable=False)})
    assert _send(sender, 'email') == Outcome('failed', reason=NOT_EMAILABLE, sent_via='metawiki')


@pytest.mark.parametrize('nl, meta', [(None, None), (False, None)])
def test_an_account_meta_does_not_know_is_an_error_and_not_not_emailable(app, nl, meta):
    sender, _ = _sender({('nlwiki', 'email'): FakeClient('nlwiki', emailable=nl),
                         ('metawiki', 'email'): FakeClient('metawiki', emailable=meta)})
    assert _send(sender, 'email') == Outcome('failed', reason=API_ERROR,
                                             error_code='no_such_account', sent_via='metawiki')


def test_an_account_missing_on_the_consultations_wiki_is_still_mailed_from_meta(app):
    nl, meta = FakeClient('nlwiki', emailable=None), FakeClient('metawiki')
    sender, _ = _sender({('nlwiki', 'email'): nl, ('metawiki', 'email'): meta})
    assert _send(sender, 'email') == Outcome('sent', sent_via='metawiki')


def test_a_refusal_after_a_passing_check_is_refused_and_not_retried_from_meta(app):
    nl = FakeClient('nlwiki', fail=WikiBotError(NOT_EMAILABLE, 'nowikiemail'))
    meta = FakeClient('metawiki')
    sender, made = _sender({('nlwiki', 'email'): nl, ('metawiki', 'email'): meta})
    assert _send(sender, 'email') == Outcome('failed', reason='refused', error_code='nowikiemail',
                                             sent_via='nlwiki')
    assert ('metawiki', 'email') not in made


@pytest.mark.parametrize('error', [
    WikiBotError(BLOCKED, 'blocked'), WikiBotError(LAGGED, 'maxlag'),
    WikiBotError(OUTCOME_UNKNOWN, 'timeout'), WikiBotError(API_ERROR, 'readonly'),
])
@pytest.mark.parametrize('channel', ['email', 'talk'])
def test_other_failures_keep_the_clients_reason_and_code(app, error, channel):
    sender, _ = _sender({('nlwiki', channel): FakeClient('nlwiki', fail=error)})
    assert _send(sender, channel) == Outcome('failed', reason=error.reason, error_code=error.code,
                                             sent_via='nlwiki')


@pytest.mark.parametrize('fields', [{'allows': False}, {'opted_out': True}])
def test_a_talk_page_that_keeps_bots_out_or_opted_out_gets_no_post(app, fields):
    talk = FakeClient('nlwiki', **fields)
    sender, _ = _sender({('nlwiki', 'talk'): talk})
    assert _send(sender, 'talk') == Outcome('failed', reason='nobots', sent_via='nlwiki')
    assert talk.posts == []


def test_a_talk_post_is_signed_and_titled(app):
    talk = FakeClient('nlwiki')
    sender, _ = _sender({('nlwiki', 'talk'): talk})
    assert _send(sender, 'talk') == Outcome('sent', sent_via='nlwiki')
    username, title, text = talk.posts[0]
    assert username == 'Tester' and title.startswith('Proto:') and text.endswith('~~~~')


@pytest.mark.parametrize('approved, gap', [(None, 10.0), ({'nlwiki': '#581'}, 2.0)])
def test_talk_posts_on_one_wiki_are_spaced_by_its_interval(app, approved, gap):
    now = [100.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds
    talk = FakeClient('nlwiki')
    sender, _ = _sender({('nlwiki', 'talk'): talk}, approved=approved, sleep=sleep,
                        clock=lambda: now[0])
    _send(sender, 'talk')
    now[0] += 1.0
    _send(sender, 'talk')
    assert slept == [pytest.approx(gap - 1.0)] and len(talk.posts) == 2


def test_the_sender_closes_its_clients(app):
    talk = FakeClient('nlwiki')
    sender, _ = _sender({('nlwiki', 'talk'): talk})
    _send(sender, 'talk')
    sender.close()
    assert talk.closed


# ── Where a real sender may be built (#576 part a) ───────────────────────────
#
# The real sender is built in exactly one function, for a super admin's send to a
# consultation's staff. The staff dry run passes the dry-run sender, written out
# literally; the scheduled command and the participant routes go through
# services/reminder_participant_run.py, which takes no sender (#576 part c). These
# tests read the source of every production module, so a second place that builds or
# passes a real sender fails here.

V2 = Path(__file__).parents[1]
_NOT_PRODUCTION = {'tests', 'frontend', 'node_modules', 'static', '__pycache__', '.venv'}


def _production_sources():
    """(path relative to v2, source) for every Python module the app can import."""
    for folder, folders, files in os.walk(V2):
        folders[:] = sorted(d for d in folders if d not in _NOT_PRODUCTION)
        for name in sorted(files):
            if name.endswith('.py'):
                path = Path(folder) / name
                yield path.relative_to(V2).as_posix(), path.read_text(encoding='utf-8')


def _inside(tree):
    """(node, name of the innermost function around it) for every node."""
    def walk(node, function):
        for child in ast.iter_child_nodes(node):
            inner = (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                     else function)
            yield child, function
            yield from walk(child, inner)
    return walk(tree, None)


def _called_name(node):
    if isinstance(node, ast.Call):
        return getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
    return None


def _calls(*names):
    """Sorted (file, function) for every call of one of these names in production code."""
    return sorted((path, function)
                  for path, source in _production_sources()
                  for node, function in _inside(ast.parse(source))
                  if _called_name(node) in names)


def test_the_real_sender_is_built_in_one_place_only():
    assert _calls('LiveSender') == [('services/reminder_staff_run.py', 'run_staff_send')]
    # No other module so much as names it (an alias, a getattr, a re-export), except
    # the batch, which names it to refuse it on a run without an audience.
    assert sorted(path for path, source in _production_sources() if 'LiveSender' in source) == [
        'services/reminder_batch.py', 'services/reminder_sender.py',
        'services/reminder_staff_run.py']
    staff_run = (V2 / 'services' / 'reminder_staff_run.py').read_text(encoding='utf-8')
    assert staff_run.count('LiveSender') == 2          # the import and the one call


def test_the_real_send_is_reached_from_the_super_admin_action_only():
    assert _calls('run_staff_send') == [('app.py', '_send_staff_reminder_api_payload')]
    assert _calls('_send_staff_reminder_api_payload', 'send_staff_reminder') == [
        ('api/admin_routes.py', 'post_staff_reminder_send')]
    # The batch is reached three ways: the scheduled command (through the participant
    # run, under its imported name), the participant run itself, and the staff run.
    assert _calls('run_batch', 'run_reminder_batch') == [
        ('app.py', 'process_reminders_cmd'),
        ('services/reminder_participant_run.py', 'run'),
        ('services/reminder_staff_run.py', '_staff_run')]


def test_every_sender_handed_on_is_listed_here():
    passed = sorted(
        (path, function, ast.unparse(keyword.value))
        for path, source in _production_sources()
        for node, function in _inside(ast.parse(source))
        if isinstance(node, ast.Call)
        for keyword in node.keywords if keyword.arg == 'sender')
    assert passed == [
        ('services/reminder_batch.py', 'run_batch', 'sender'),
        ('services/reminder_participant_run.py', 'run', '_dry_run_sender()'),
        ('services/reminder_staff_run.py', '_staff_run', 'sender'),
        ('services/reminder_staff_run.py', 'run_staff_dry_run', 'DryRunSender()'),
        ('services/reminder_staff_run.py', 'run_staff_send', 'sender'),
    ]
    # run_batch takes its sender by keyword only, so the list above cannot be sidestepped
    # with a positional argument.
    batch = ast.parse((V2 / 'services' / 'reminder_batch.py').read_text(encoding='utf-8'))
    run_batch = next(n for n in batch.body if getattr(n, 'name', None) == 'run_batch')
    assert 'sender' in [a.arg for a in run_batch.args.kwonlyargs]


def test_the_app_hands_on_no_sender_and_the_staff_dry_run_uses_the_dry_run_sender():
    app_source = (V2 / 'app.py').read_text(encoding='utf-8')
    assert 'LiveSender' not in app_source and 'sender=' not in app_source
    staff_run = (V2 / 'services' / 'reminder_staff_run.py').read_text(encoding='utf-8')
    assert staff_run.count('sender=DryRunSender()') == 1


def test_the_staff_send_works_out_its_audience_itself():
    """No caller can hand the staff run its recipients: neither entry point nor the
    shared run takes an audience, and the run passes its own to the batch."""
    tree = ast.parse((V2 / 'services' / 'reminder_staff_run.py').read_text(encoding='utf-8'))
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in ('run_staff_send', 'run_staff_dry_run', '_staff_run'):
        args = functions[name].args
        taken = {a.arg for a in args.args + args.kwonlyargs}
        assert not taken & {'audience', 'staff', 'recipients', 'who'}, name
    handed = [(_called_name(node), ast.unparse(keyword.value))
              for node in ast.walk(functions['_staff_run']) if isinstance(node, ast.Call)
              for keyword in node.keywords if keyword.arg == 'audience']
    assert sorted(handed) == [('record_reminder', 'audience'), ('run_batch', 'audience')]


def test_every_staff_run_refusal_has_its_answer():
    from api.admin_routes import _STAFF_REFUSAL_TEXT
    from services.reminder_staff_run import REFUSALS
    assert set(_STAFF_REFUSAL_TEXT) == set(REFUSALS)
    codes = [code for code, _ in _STAFF_REFUSAL_TEXT.values()]
    assert len(set(codes)) == len(codes)


def test_the_app_names_no_sender_and_the_command_runs_the_participant_run():
    """app.py hands no sender to anything (#576 part c): the command and the participant
    routes go through services/reminder_participant_run.py, which takes none. The pins on
    that module are in tests/test_reminder_participant_run.py."""
    source = (Path(__file__).parents[1] / 'app.py').read_text(encoding='utf-8')
    assert 'LiveSender' not in source and 'DryRunSender' not in source
    assert 'sender=' not in source
    assert 'from services.reminder_participant_run import run as run_reminder_batch' in source


# ── The client's opt-out category check ──────────────────────────────────────

def _client(answer):
    session = FakeSession(answer)
    return WikiBotClient('nlwiki', credentials=None, user_agent='t',
                         session_factory=lambda: session), session


def test_the_opt_out_category_is_the_wikis_own_and_read_once():
    def answer(method, params):
        if params.get('meta') == 'siteinfo':
            return {'query': {'general': {'lang': 'nl'}}}
        if params.get('meta') == 'allmessages':
            assert params['amlang'] == 'nl'
            return {'query': {'allmessages': [{'content': 'Geen berichten'}]}}
        assert params['clcategories'] == 'Category:Geen berichten'
        return {'query': {'pages': [{'categories': [{'title': 'Categorie:Geen berichten'}]}]}}
    client, session = _client(answer)
    assert client.talk_page_opted_out('Tester') is True
    assert client.talk_page_opted_out('Other') is True
    assert sum(1 for c in session.calls if c[2].get('meta') == 'allmessages') == 1


def test_the_default_category_is_used_when_the_wiki_has_none():
    def answer(method, params):
        if params.get('meta') == 'siteinfo':
            return {'query': {'general': {'lang': 'en'}}}
        if params.get('meta') == 'allmessages':
            return {'query': {'allmessages': [{'missing': True}]}}
        assert params['clcategories'] == 'Category:Opted-out of message delivery'
        return {'query': {'pages': [{}]}}
    client, _ = _client(answer)
    assert client.talk_page_opted_out('Tester') is False


# ── Fixes from the B3 review ─────────────────────────────────────────────────

HOSTILE = "{{subst:x}} [[Category:y]] [[User:Z]] ~~~~ <!-- '' </nowiki>\n== h =="


@pytest.mark.parametrize('close', ['</nowiki>', '</NOWIKI>', '</NoWiki >', '</nowiki\t>'])
def test_an_organizer_title_is_plain_text_on_a_talk_page(app, close):
    body = build_talk([_rem(named=True, title=HOSTILE.replace('</nowiki>', close))],
                      SETTINGS).body
    assert len(re.findall(r'<\s*/\s*nowiki', body, re.IGNORECASE)) == 1
    inner = body.split('<nowiki>', 1)[1].split('</nowiki>', 1)[0]
    outside = body.replace('<nowiki>' + inner + '</nowiki>', '')
    assert 'Category:y' in inner and '\n' not in inner
    for live in ('{{subst', '[[Category', '[[User:Z', '~~~~', '<!--', '== h'):
        assert live not in outside
    assert body.count('</nowiki>') == 1


def test_a_mail_keeps_the_title_as_written(app):
    assert 'Library hours' in build_email([_rem()], SETTINGS).subject
    assert '<nowiki>' not in build_email([_rem()], SETTINGS).body


def test_messages_are_english_even_when_the_language_has_the_texts(app, monkeypatch):
    dutch = {key: f'NL {key}' for key in i18n._MESSAGES['en'] if key.startswith('reminder-')}
    monkeypatch.setitem(i18n._MESSAGES, 'nl', {**i18n._MESSAGES.get('nl', {}), **dutch})
    mail = build_email([_rem(language='nl')], SETTINGS)
    talk = build_talk([_rem(conversation=_conv(language='nl', named=True))], SETTINGS)
    for text in (mail.subject, mail.body, talk.subject, talk.body, talk.summary):
        assert 'NL reminder-' not in text


def test_the_footer_counts_consultations_not_reminders(app):
    conv = _conv()
    two = [_rem(PHASE_OPENED, conversation=conv), _rem(PHASE_CLOSING, 'argument_mapping',
                                                       conversation=conv)]
    assert 'this consultation' in build_email(two, SETTINGS).body
    assert 'these consultations' in build_email([_rem(), _rem(title='Park', slug='park')],
                                                SETTINGS).body


def test_a_block_on_meta_is_reported_from_meta(app):
    nl = FakeClient('nlwiki', emailable=False)
    meta = FakeClient('metawiki', fail=WikiBotError(BLOCKED, 'blocked'))
    sender, _ = _sender({('nlwiki', 'email'): nl, ('metawiki', 'email'): meta})
    assert _send(sender, 'email') == Outcome('failed', reason=BLOCKED, error_code='blocked',
                                             sent_via='metawiki')


def test_after_a_block_on_meta_later_fallbacks_do_not_ask_meta_again(app):
    nl = FakeClient('nlwiki', emailable=False)
    meta = FakeClient('metawiki', fail=WikiBotError(BLOCKED, 'blocked'))
    tries = []
    meta.mail_status = lambda username: tries.append(username) or True
    sender, _ = _sender({('nlwiki', 'email'): nl, ('metawiki', 'email'): meta})
    _send(sender, 'email')
    assert _send(sender, 'email') == Outcome('failed', reason=BLOCKED, sent_via='metawiki')
    assert len(tries) == 1


def test_a_mail_title_stays_on_one_line(app):
    message = build_email([_rem(title='Library\n--\nReplies are read\r\nhours')], SETTINGS)
    assert 'Library -- Replies are read hours' in message.subject
    assert 'Library -- Replies are read hours' in message.body
    assert '\nReplies are read' not in message.body


def test_spacing_still_applies_after_a_failed_post(app):
    now = [100.0]
    slept = []
    talk = FakeClient('nlwiki', fail=WikiBotError(OUTCOME_UNKNOWN, 'timeout'))
    sender, _ = _sender({('nlwiki', 'talk'): talk}, sleep=slept.append, clock=lambda: now[0])
    _send(sender, 'talk')
    _send(sender, 'talk')
    assert slept == [pytest.approx(10.0)]


def test_each_client_is_opened_once_and_all_are_closed(app):
    nl, meta = FakeClient('nlwiki', emailable=False), FakeClient('metawiki')
    clients = {('nlwiki', 'email'): nl, ('metawiki', 'email'): meta}
    with LiveSender(client_for=lambda w, c: clients[(w, c)], messages=SETTINGS) as sender:
        _send(sender, 'email')
        _send(sender, 'email')
    assert nl.closed and meta.closed and len(meta.sent) == 2


def test_a_message_that_cannot_be_built_fails_before_any_wiki_is_asked(app):
    sender, made = _sender({})
    outcome = sender.send(channel='email', wiki='nlwiki', participation=PERSON,
                          reminders=[_rem('newsletter')])
    assert outcome == Outcome('failed', reason='api_error', error_code='bad_message')
    assert made == []


@pytest.mark.parametrize('kind', REMINDER_TYPES)
def test_an_unnamed_note_carries_no_title_slug_or_consultation_link(app, kind):
    for reminders in ([_rem(kind, title='Hidden', slug='hidden')],
                      [_rem(kind, title='Hidden', slug='hidden'), _rem(kind, title='Also', slug='also')]):
        message = build_talk(reminders, SETTINGS)
        text = message.subject + message.body + message.summary
        assert 'Hidden' not in text and 'hidden' not in text and '/c/' not in text


def test_the_fake_client_matches_the_real_one():
    import inspect
    for name in ('is_emailable', 'mail_status', 'send_email', 'talk_page_allows_bot', 'talk_page_opted_out',
                 'post_talk_section', 'close'):
        real = inspect.signature(getattr(WikiBotClient, name))
        fake = inspect.signature(getattr(FakeClient, name))
        assert list(real.parameters) == list(fake.parameters), name


def test_unapproved_fallback_is_not_contacted(app):
    local = FakeClient('nlwiki', emailable=False)
    sender, made = _sender({('nlwiki', 'email'): local},
                           destination_allowed=lambda wiki: wiki == 'nlwiki')
    outcome = _send(sender, 'email')
    assert outcome == Outcome('failed', reason='api_error', error_code='wiki_not_approved')
    assert made == [('nlwiki', 'email')]
    assert local.sent == []


def test_deployment_can_name_one_public_operator_without_naming_recipients(app):
    from app import _reminder_message_settings
    from services.reminder_messages import build_not_emailable_note
    app.config.update(OAUTH_REDIRECT_URI='https://proto.example/oauth-callback',
                      REMINDERS_OPERATOR_USERNAME='Example Éditeur')
    settings = _reminder_message_settings()
    for message in (build_email([_rem()], settings), build_talk([_rem(named=False)], settings),
                    build_not_emailable_note(settings)):
        assert message.body.count('https://meta.wikimedia.org/wiki/User:Example_%C3%89diteur') == 1
        assert message.body.count('https://proto.example/reminders') == 1
        assert PERSON.participant.mw_username not in message.body


@pytest.mark.parametrize('bad', ['https://example.org', 'Name\nSecond line', '[[Other]]', '~~~~'])
def test_operator_cannot_supply_a_different_destination_or_wikitext(app, bad):
    from dataclasses import replace
    with pytest.raises(ValueError):
        build_talk([_rem()], replace(SETTINGS, operator_username=bad))
