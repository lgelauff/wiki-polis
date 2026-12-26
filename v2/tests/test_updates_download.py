"""Site admins' download of who agreed to updates for one consultation (#323).

The one place where participants' usernames leave the app in bulk. Synthetic names only.
"""

import csv
import io
import json
import re
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, AuditEvent, Conversation, ConversationBan,
                FeaturedStatement, Participant, Participation, ReminderOptIn, db)
from services import reminder_settings, updates_download
from services.informed_voting import build_informed_voting_state
from services.reminders import PHASE_CLOSING, PHASE_OPENED, REMINDER_TYPES, RESULTS
from tests.conftest import _xid, login

STATE = '/api/v1/admin/conversations/{}/updates-download'
FILES = '/api/v1/admin/conversations/{}/updates-downloads'
BOM = b'\xef\xbb\xbf'
_ids = iter(range(40000, 50000))


def _conversation(slug, **fields):
    fields.setdefault('access_policy', 'public')
    conv = Conversation(slug=slug, polis_id=f'{slug[:6]:x<10}', title=f'Title of {slug}',
                        active=True, **fields)
    db.session.add(conv)
    db.session.commit()
    return conv


def _person(username, **fields):
    n = next(_ids)
    fields.setdefault('mw_user_id', n)
    person = Participant(mw_username=username, xid=_xid(n), **fields)
    db.session.add(person)
    db.session.commit()
    return person


def _join(conv, person, pseudonym, ticks=(), **fields):
    """Join with these (channel, message type) ticks; a bare channel means every type."""
    joined = Participation(participant_id=person.id, conversation_id=conv.id,
                           pseudonym=pseudonym, **fields)
    db.session.add(joined)
    db.session.flush()
    for tick in ticks:
        if isinstance(tick, str):
            reminder_settings.opt_in(joined, [tick])
        else:
            db.session.add(ReminderOptIn(participation_id=joined.id, channel=tick[0],
                                         reminder_type=tick[1]))
    db.session.commit()
    return joined


@pytest.fixture
def world(app):
    """Consultation "here" with every kind of account, and "elsewhere" with one opt-in."""
    here, elsewhere = _conversation('here'), _conversation('elsewhere')
    people = {
        # Joined late, sorts first: the file is in username order, not join order.
        'both': _person('Zofia Both'),
        'mail': _person('Mail Only'),
        'talk': _person('Talk Only'),
        'none': _person('Ticked Nothing'),
        # Revealed their identity, and declined to: both appear, by username.
        'revealed': _person('Revealed Rita'),
        # Agreed elsewhere, joined here without a tick.
        'agreed_elsewhere': _person('Elsewhere Only'),
        # Some types only: has not agreed to "updates" on that channel.
        'results_only': _person('Results Only'),
        'part_mail_all_talk': _person('Part Mail All Talk'),
        'banned': _person('Banned Now'),
        'unbanned': _person('Ban Lifted'),
        'demo': _person('Demo Account', is_demo=True),
        'code': _person(None, mw_user_id=None, account_kind=ACCOUNT_KIND_VOUCHER,
                        conversation_id=here.id),
        'code_named': _person('Code With Name', account_kind=ACCOUNT_KIND_VOUCHER,
                              conversation_id=here.id),
        'never_joined': _person('Never Joined'),
        'organizer': _person('Olga Organizer'),
        'moderator': _person('Mo Moderator'),
        'admin': _person('Site Admin', is_global_admin=True),
    }
    _join(here, people['both'], 'amber-otter', ['email', 'talk'])
    _join(here, people['mail'], 'brisk-heron', ['email'])
    _join(here, people['talk'], 'calm-lynx', ['talk'])
    _join(here, people['none'], 'dusty-finch')
    _join(here, people['revealed'], 'eager-newt', ['email', 'talk'],
          public_username='Revealed Rita', revealed_at=datetime(2026, 11, 1))
    _join(here, people['agreed_elsewhere'], 'faint-mole')
    _join(elsewhere, people['agreed_elsewhere'], 'gentle-wren', ['email', 'talk'])
    _join(here, people['results_only'], 'hazy-stoat', [('email', RESULTS)])
    _join(here, people['part_mail_all_talk'], 'icy-crane',
          [('email', PHASE_OPENED), ('email', PHASE_CLOSING), 'talk'])
    _join(here, people['banned'], 'jolly-pike', ['email', 'talk'])
    _join(here, people['unbanned'], 'keen-shrew', ['email'])
    _join(here, people['demo'], 'lucky-vole', ['email', 'talk'])
    _join(here, people['code'], 'mild-tern', ['email', 'talk'])
    _join(here, people['code_named'], 'neat-skink', ['email', 'talk'])
    _join(here, people['organizer'], 'odd-marten', ['talk'])
    _join(here, people['moderator'], 'pale-ibis')
    db.session.add_all([
        ConversationBan(conversation_id=here.id, participant_id=people['banned'].id),
        ConversationBan(conversation_id=here.id, participant_id=people['unbanned'].id,
                        lifted_at=datetime(2026, 11, 2)),
        AdminRole(participant_id=people['organizer'].id, conversation_id=here.id,
                  role='organizer'),
        AdminRole(participant_id=people['moderator'].id, conversation_id=here.id,
                  role='moderator'),
    ])
    db.session.commit()
    return {'here': here, 'elsewhere': elsewhere, **people}


# What the files for "here" hold: username -> (wiki-mail, talk page).
EXPECTED = {
    'Ban Lifted': ('yes', 'no'),
    'Mail Only': ('yes', 'no'),
    'Olga Organizer': ('no', 'yes'),
    'Part Mail All Talk': ('no', 'yes'),
    'Revealed Rita': ('yes', 'yes'),
    'Talk Only': ('no', 'yes'),
    'Zofia Both': ('yes', 'yes'),
}
ABSENT = ('Ticked Nothing', 'Elsewhere Only', 'Results Only', 'Banned Now', 'Demo Account',
          'Code With Name', 'Never Joined', 'Mo Moderator', 'Site Admin')


def _usernames():
    return [name for (name,) in db.session.query(Participant.mw_username) if name]


def _pseudonyms():
    return [name for (name,) in db.session.query(Participation.pseudonym)]


def _admin(client, world):
    login(client, world['admin'].mw_username)
    return client


def _fetch(client, conv, file):
    response = client.post(FILES.format(conv.id), json={'file': file})
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def _csv_rows(response):
    assert response.data.startswith(BOM)
    return list(csv.reader(io.StringIO(response.data.decode('utf-8-sig'), newline='')))


def _recovered(cell):
    """The documented rule back: a cell that starts with a single quote loses one."""
    return cell[1:] if cell.startswith("'") else cell


# ── Who may: site admins, by the database flag or the configuration; nobody else ──

def _sign_in(client, world, who, monkeypatch):
    if who == 'signed out':
        return
    if who == 'access-code account':
        with client.session_transaction() as sess:
            sess['xid'] = world['code'].xid
        return
    login(client, world[who].mw_username)


@pytest.mark.parametrize('who, status, code', [
    ('signed out', 401, 'unauthorized'),
    ('organizer', 403, 'forbidden'),
    ('moderator', 403, 'forbidden'),
    ('both', 403, 'forbidden'),
    ('access-code account', 403, 'logout_required'),
])
def test_everyone_but_a_site_admin_is_refused_without_any_of_the_data(
        client, world, monkeypatch, who, status, code):
    _sign_in(client, world, who, monkeypatch)
    conv = world['here']
    answers = [client.get(STATE.format(conv.id))]
    answers += [client.post(FILES.format(conv.id), json={'file': file})
                for file in (*updates_download.FILES, 'no-such-file')]
    answers.append(client.post(FILES.format(conv.id)))
    for response in answers:
        assert response.status_code == status
        assert response.mimetype == 'application/json'
        assert 'Content-Disposition' not in response.headers
        assert set(response.get_json()) == {'error'}
        assert response.get_json()['error']['code'] == code
        text = response.get_data(as_text=True)
        assert not [name for name in _usernames() + _pseudonyms() if name in text]
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0


def test_a_site_admin_from_the_configuration_alone_gets_the_counts_and_the_files(
        client, world, monkeypatch):
    """A configured site admin cannot be given the flag, so the configuration counts.
    The audit row names their participant row."""
    import app as app_module
    configured = world['mail']
    assert not configured.is_global_admin
    monkeypatch.setattr(app_module, 'ADMIN_USERS', [configured.mw_username])
    login(client, configured.mw_username)
    conv = world['here']
    assert client.get(STATE.format(conv.id)).get_json() == {'data': {'email': 4, 'talk': 5}}
    rows = _csv_rows(_fetch(client, conv, 'csv'))
    assert {row[0] for row in rows[1:]} == set(EXPECTED)
    _fetch(client, conv, 'talk_list')
    assert [(row.actor_participant_id, row.target_id) for row in AuditEvent.query.filter_by(
        operation='updates.download').order_by(AuditEvent.id)] == [
        (configured.id, 'csv'), (configured.id, 'talk_list')]


@pytest.mark.parametrize('how', ['flag', 'configuration'])
@pytest.mark.parametrize('with_username, status', [(False, 401), (True, 403)])
def test_a_practice_account_is_refused_even_as_a_site_admin(
        client, world, monkeypatch, how, with_username, status):
    """A practice session is not a sign-in, whatever its demo participant holds."""
    practice = _conversation('practice', access_policy='demo')
    if how == 'flag':
        world['demo'].is_global_admin = True
        db.session.commit()
    else:
        import app as app_module
        monkeypatch.setattr(app_module, 'ADMIN_USERS', [world['demo'].mw_username])
    with client.session_transaction() as sess:
        sess['xid'] = world['demo'].xid
        sess['demo_conversation_id'] = practice.id
        if with_username:
            sess['username'] = world['demo'].mw_username
    conv = world['here']
    answers = [client.get(STATE.format(conv.id))]
    answers += [client.post(FILES.format(conv.id), json={'file': file})
                for file in updates_download.FILES]
    for response in answers:
        assert response.status_code == status
        assert set(response.get_json()) == {'error'}
        assert 'Content-Disposition' not in response.headers
        text = response.get_data(as_text=True)
        assert not [name for name in _usernames() + _pseudonyms() if name in text]
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0


def test_a_site_admin_banned_in_the_consultation_can_still_download(client, world):
    """Today's behaviour, pinned: a ban is about taking part in one consultation, and
    says nothing about the site admin role."""
    _join(world['here'], world['admin'], 'rare-quail')
    db.session.add(ConversationBan(conversation_id=world['here'].id,
                                   participant_id=world['admin'].id))
    db.session.commit()
    _admin(client, world)
    assert client.get(STATE.format(world['here'].id)).status_code == 200
    rows = _csv_rows(_fetch(client, world['here'], 'csv'))
    assert {row[0] for row in rows[1:]} == set(EXPECTED)


def test_the_role_is_checked_before_the_consultation_and_the_request(client, world):
    login(client, world['organizer'].mw_username)
    assert client.get(STATE.format(987654)).status_code == 403
    assert client.post(FILES.format(987654), json={'file': 'csv'}).status_code == 403
    assert client.post(FILES.format(world['here'].id), json={'nonsense': 1}).status_code == 403


def test_a_site_admin_gets_404_for_no_consultation_and_400_for_no_such_file(client, world):
    _admin(client, world)
    assert client.get(STATE.format(987654)).status_code == 404
    assert client.post(FILES.format(987654), json={'file': 'csv'}).status_code == 404
    for body in ({'file': 'everything'}, {'file': 'csv', 'more': 1}, {'file': ['csv']}, [], {}):
        refused = client.post(FILES.format(world['here'].id), json=body)
        assert refused.status_code == 400
        assert refused.get_json()['error']['code'] == 'validation_failed'
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0


def test_the_file_cannot_be_fetched_with_a_get(client, world):
    _admin(client, world)
    assert client.get(FILES.format(world['here'].id)).status_code == 405
    assert client.get(FILES.format(world['here'].id) + '?file=csv').status_code == 405


def test_without_the_csrf_token_there_is_no_file_and_no_audit_row(app, client, world):
    _admin(client, world)
    app.config['WTF_CSRF_ENABLED'] = True
    for file in updates_download.FILES:
        refused = client.post(FILES.format(world['here'].id), json={'file': file})
        assert refused.status_code == 400
        assert refused.get_json()['error']['code'] == 'csrf_failed'
        assert 'Content-Disposition' not in refused.headers
        text = refused.get_data(as_text=True)
        assert not [name for name in _usernames() if name in text]
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0
    token = client.get('/api/v1/session').get_json()['data']['csrfToken']
    accepted = client.post(FILES.format(world['here'].id), json={'file': 'csv'},
                           headers={'X-CSRFToken': token})
    assert accepted.status_code == 200
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 1


# ── What the files hold ───────────────────────────────────────────────────────

def test_the_counts_are_per_channel_and_carry_no_names(client, world):
    response = _admin(client, world).get(STATE.format(world['here'].id))
    assert response.get_json() == {'data': {'email': 4, 'talk': 5}}
    assert response.headers['Cache-Control'] == 'no-store'
    # Looking at the counts is not a download.
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0


def test_the_csv_holds_this_consultations_opt_ins_per_channel(client, world):
    rows = _csv_rows(_fetch(_admin(client, world), world['here'], 'csv'))
    assert tuple(rows[0]) == updates_download.CSV_COLUMNS == (
        'username', 'agreed_to_wiki_mail', 'agreed_to_talk_page', 'consultation', 'made_utc',
        'statements_left', 'short_title')
    assert all(len(row) == 7 for row in rows)
    # No short title given: the full title, on every row (#688).
    assert {row[6] for row in rows[1:]} == {world['here'].title}
    # No phase with statements to answer is open here: nobody has a count.
    assert {row[5] for row in rows[1:]} == {''}
    assert {row[0]: (row[1], row[2]) for row in rows[1:]} == EXPECTED
    # In username order: nothing of the order people joined in.
    assert [row[0] for row in rows[1:]] == sorted(EXPECTED, key=str.casefold)
    assert {row[3] for row in rows[1:]} == {'here'}
    made = {row[4] for row in rows[1:]}
    assert len(made) == 1 and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', made.pop())


def test_the_talk_list_holds_only_talk_page_opt_ins_one_per_line(client, world):
    response = _fetch(_admin(client, world), world['here'], 'talk_list')
    assert not response.data.startswith(BOM)
    text = response.data.decode('utf-8')
    assert text.endswith('\n') and '\r' not in text
    expected = sorted((name for name, (_, talk) in EXPECTED.items() if talk == 'yes'),
                      key=str.casefold)
    assert text.splitlines() == [f'User talk:{name}' for name in expected]
    assert 'Mail Only' not in text and 'Ban Lifted' not in text


@pytest.mark.parametrize('file', updates_download.FILES)
def test_someone_who_agreed_on_another_consultation_only_is_absent(client, world, file):
    here = _fetch(_admin(client, world), world['here'], file).data.decode('utf-8-sig')
    for name in ABSENT:
        assert name not in here
    elsewhere = _fetch(client, world['elsewhere'], file).data.decode('utf-8-sig')
    assert 'Elsewhere Only' in elsewhere
    assert not [name for name in EXPECTED if name in elsewhere]


@pytest.mark.parametrize('file', updates_download.FILES)
def test_access_code_accounts_are_never_in_a_file(client, world, file):
    """With or without a username on the row, and whatever they ticked."""
    assert ReminderOptIn.query.join(
        Participation, Participation.id == ReminderOptIn.participation_id).filter(
        Participation.participant_id.in_([world['code'].id, world['code_named'].id])
    ).count() == 4 * len(updates_download.UPDATE_TYPES)
    text = _fetch(_admin(client, world), world['here'], file).data.decode('utf-8-sig')
    assert 'Code With Name' not in text
    assert len(text.splitlines()) == {'csv': 1 + len(EXPECTED), 'talk_list': 5}[file]


@pytest.mark.parametrize('file', updates_download.FILES)
def test_no_pseudonym_is_in_a_file_and_identity_reveal_changes_nothing(client, world, file):
    response = _fetch(_admin(client, world), world['here'], file)
    text = response.data.decode('utf-8-sig')
    pseudonyms = _pseudonyms()
    assert len(pseudonyms) == 16
    assert not [name for name in pseudonyms if name in text]
    assert not [name for name in pseudonyms if name in str(response.headers)]
    # Zofia declined to reveal her identity, Rita revealed hers: both are in, by username.
    assert 'Zofia Both' in text and 'Revealed Rita' in text
    # Nothing that could be joined to a pseudonym elsewhere: no id of any kind.
    ids = {str(row.id) for row in Participation.query} | {world['here'].polis_id}
    cells = (set(text.replace('\r', '').replace('\n', ',').split(','))
             if file == 'talk_list' else {c for row in _csv_rows(response) for c in row})
    assert not ids & {cell.strip('"') for cell in cells}


def test_a_practice_consultation_has_nobody(client, world):
    practice = _conversation('practice', access_policy='demo')
    _join(practice, world['both'], 'quiet-gecko', ['email', 'talk'])
    assert _admin(client, world).get(STATE.format(practice.id)).get_json() == {
        'data': {'email': 0, 'talk': 0}}
    assert len(_csv_rows(_fetch(client, practice, 'csv'))) == 1
    assert _fetch(client, practice, 'talk_list').data == b''


def test_a_closed_consultation_can_still_be_downloaded(client, world):
    """One last update after closing is covered by the opt-in (owner, #323)."""
    world['here'].active = False
    world['here'].closed_at = datetime(2026, 12, 1)
    db.session.commit()
    rows = _csv_rows(_fetch(_admin(client, world), world['here'], 'csv'))
    assert {row[0] for row in rows[1:]} == set(EXPECTED)


# ── Spreadsheet formulas, quoting, encoding ───────────────────────────────────

AWKWARD = ['=SUM(A1:A9)', '+Plus', '-Minus', '@At', "'Quoted", "'=Both", 'Comma, "Quote"',
           'Ünï Çødé 名前', ' Leading space']


def test_a_username_is_never_read_as_a_formula_and_stays_recoverable(client, app):
    conv = _conversation('awkward')
    admin = _person('Plain Admin', is_global_admin=True)
    for n, name in enumerate(AWKWARD):
        _join(conv, _person(name), f'pseudonym-{n}', ['email', 'talk'])
    login(client, admin.mw_username)
    response = _fetch(client, conv, 'csv')
    cells = [row[0] for row in _csv_rows(response)[1:]]
    assert not [cell for cell in cells if cell.startswith(('=', '+', '-', '@', '\t', '\r'))]
    assert sorted(_recovered(cell) for cell in cells) == sorted(AWKWARD)
    # Every cell is quoted, and a quote inside a name is doubled.
    assert b'"Comma, ""Quote"""' in response.data
    assert all(line.startswith('"') for line in response.data[3:].decode().splitlines())
    talk = _fetch(client, conv, 'talk_list').data.decode('utf-8')
    assert sorted(talk.splitlines()) == sorted(f'User talk:{name}' for name in AWKWARD)


def test_a_name_with_a_line_break_cannot_add_a_line_of_its_own(client, app):
    conv = _conversation('broken')
    admin = _person('Plain Admin', is_global_admin=True)
    _join(conv, _person('Honest'), 'pseudonym-a', ['talk'])
    _join(conv, _person('Forged\nUser talk:Victim'), 'pseudonym-b', ['email', 'talk'])
    # At the end too: it would leave an empty line in the list.
    _join(conv, _person('Trailing\n'), 'pseudonym-c', ['email', 'talk'])
    _join(conv, _person('Return\r'), 'pseudonym-d', ['email', 'talk'])
    login(client, admin.mw_username)
    assert _fetch(client, conv, 'talk_list').data == b'User talk:Honest\n'
    assert [row[0] for row in _csv_rows(_fetch(client, conv, 'csv'))[1:]] == ['Honest']
    assert client.get(STATE.format(conv.id)).get_json() == {'data': {'email': 0, 'talk': 1}}


def test_the_slug_cannot_break_out_of_the_file_name(app):
    conv = Conversation(id=5, slug='a/../b "c"\r\nX: y', title='T')
    made = datetime(2026, 12, 10, 3, 4, 5, tzinfo=timezone.utc)
    for file, ending in (('csv', '.csv'), ('talk_list', '.txt')):
        name = updates_download.build(conv, file, made).filename
        assert re.fullmatch(r'[A-Za-z0-9_-]+', name.removesuffix(ending))
        assert name.endswith(f'-20261210T030405Z{ending}')


# ── The response: an attachment, never cached, never on disk ──────────────────

@pytest.mark.parametrize('file, mimetype, pattern', [
    ('csv', 'text/csv', r'updates-agreed-here-\d{8}T\d{6}Z\.csv'),
    ('talk_list', 'text/plain', r'updates-talk-pages-here-\d{8}T\d{6}Z\.txt'),
])
def test_the_file_is_an_attachment_named_by_consultation_and_time_and_not_cacheable(
        client, world, file, mimetype, pattern):
    response = _fetch(_admin(client, world), world['here'], file)
    assert response.mimetype == mimetype
    assert response.mimetype_params.get('charset', '').lower() == 'utf-8'
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Cookie' in response.headers['Vary']
    assert response.headers['X-Content-Type-Options'] == 'nosniff'
    assert 'ETag' not in response.headers and 'Last-Modified' not in response.headers
    disposition = response.headers['Content-Disposition']
    assert re.fullmatch(rf'attachment; filename="{pattern}"', disposition)
    # The time in the name is the time in the audit row (UTC).
    event = AuditEvent.query.filter_by(operation='updates.download').one()
    assert event.ts.strftime('%Y%m%dT%H%M%SZ') in disposition


@pytest.mark.parametrize('file', updates_download.FILES)
def test_nothing_is_written_to_disk(client, world, tmp_path, monkeypatch, file):
    import builtins
    import os
    import tempfile

    def files():
        return {path for path in tmp_path.rglob('*')
                if path.is_file() and 'sessions' not in path.parts
                and not path.name.startswith('test.db')}

    before = files()
    assert not _fetch(_admin(client, world), world['here'], file).direct_passthrough
    assert files() == before

    # And the builder itself opens nothing: no file, no temporary file.
    def refuse(*args, **kwargs):
        raise AssertionError('the download opened a file')

    for owner, name in ((builtins, 'open'), (io, 'open'), (os, 'open'),
                        (tempfile, 'mkstemp'), (tempfile, 'NamedTemporaryFile'),
                        (tempfile, 'TemporaryFile'), (tempfile, 'SpooledTemporaryFile')):
        monkeypatch.setattr(owner, name, refuse)
    built = updates_download.build(world['here'], file, datetime.now(timezone.utc))
    monkeypatch.undo()
    assert isinstance(built.body, bytes) and built.rows > 0


# ── The audit row ─────────────────────────────────────────────────────────────

def test_each_download_writes_one_audit_row_with_counts_and_no_names(client, world):
    _admin(client, world)
    _fetch(client, world['here'], 'csv')
    _fetch(client, world['here'], 'talk_list')
    _fetch(client, world['elsewhere'], 'csv')
    events = AuditEvent.query.filter_by(operation='updates.download').order_by(
        AuditEvent.id).all()
    assert [(e.actor_participant_id, e.conversation_id, e.target_type, e.target_id,
             e.outcome, e.detail) for e in events] == [
        (world['admin'].id, world['here'].id, 'updates_download', 'csv', 'ok',
         {'rows': 7, 'email': 4, 'talk': 5}),
        (world['admin'].id, world['here'].id, 'updates_download', 'talk_list', 'ok',
         {'rows': 5, 'talk': 5}),
        (world['admin'].id, world['elsewhere'].id, 'updates_download', 'csv', 'ok',
         {'rows': 1, 'email': 1, 'talk': 1}),
    ]
    assert all(event.ts is not None for event in events)
    blob = json.dumps([[e.target_id, e.target_type, e.detail] for e in events])
    assert not [name for name in _usernames() + _pseudonyms() if name in blob]


def test_no_file_when_the_audit_row_cannot_be_written(app, client, world, monkeypatch):
    app.config['PROPAGATE_EXCEPTIONS'] = False
    _admin(client, world)

    def fail():
        raise RuntimeError('database gone')

    monkeypatch.setattr(db.session, 'commit', fail)
    response = client.post(FILES.format(world['here'].id), json={'file': 'csv'})
    monkeypatch.undo()
    db.session.rollback()
    assert response.status_code == 500
    assert 'Content-Disposition' not in response.headers
    assert AuditEvent.query.filter_by(operation='updates.download').count() == 0
    text = response.get_data(as_text=True)
    assert not [name for name in _usernames() if name in text]


def test_usernames_do_not_reach_the_log(client, world, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    _admin(client, world)
    for file in updates_download.FILES:
        _fetch(client, world['here'], file)
    logged = '\n'.join(f'{record.getMessage()} {record.__dict__}' for record in caplog.records)
    assert 'updates.download' in logged
    assert not [name for name in EXPECTED if name in logged]


# ── The rule that makes someone "agreed" ──────────────────────────────────────

def test_the_update_types_are_named_here_and_a_new_reminder_type_changes_nothing(
        client, world, monkeypatch):
    assert updates_download.UPDATE_TYPES == (PHASE_OPENED, PHASE_CLOSING, RESULTS)
    _admin(client, world)

    def files():
        # Without the last column: the time made differs per download.
        return ([row[:4] for row in _csv_rows(_fetch(client, world['here'], 'csv'))[1:]],
                _fetch(client, world['here'], 'talk_list').data)

    before = files()
    # A fourth reminder type arrives: nobody has it from the join ticks, one person
    # ticked it and nothing else.
    import services.reminders
    extended = (*REMINDER_TYPES, 'unanswered_items')
    monkeypatch.setattr(services.reminders, 'REMINDER_TYPES', extended)
    monkeypatch.setattr(reminder_settings, 'REMINDER_TYPES', extended)
    joined = Participation.query.filter_by(participant_id=world['none'].id).one()
    db.session.add_all([
        ReminderOptIn(participation_id=joined.id, channel=channel,
                      reminder_type='unanswered_items') for channel in ('email', 'talk')])
    db.session.commit()
    assert files() == before
    assert [row[0] for row in before[0]] == sorted(EXPECTED, key=str.casefold)


def test_agreed_means_every_message_type_on_that_channel(app):
    conv = _conversation('types')
    update_types = updates_download.UPDATE_TYPES
    other_types = tuple(kind for kind in REMINDER_TYPES if kind not in update_types)
    assert other_types          # a reminder type that is no update exists (#602)
    for n, kinds in enumerate([update_types, update_types[:-1], update_types[:1], (),
                               # A reminder type that is no update: it does not make
                               # someone agreed, and leaving it off does not undo it.
                               REMINDER_TYPES, other_types]):
        _join(conv, _person(f'Person {n}'), f'pseudonym-{n}',
              [('email', kind) for kind in kinds])
    # A type from a newer version does not count for or against.
    joined = _join(conv, _person('Person 9'), 'pseudonym-9', ['talk'])
    db.session.add(ReminderOptIn(participation_id=joined.id, channel='email',
                                 reminder_type='from_the_future'))
    db.session.commit()
    assert updates_download.agreed_accounts(conv) == [
        updates_download.Agreed('Person 0', email=True, talk=False),
        updates_download.Agreed('Person 4', email=True, talk=False),
        updates_download.Agreed('Person 9', email=False, talk=True),
    ]


# ── Statements left (#689) ───────────────────────────────────────────────────

class Polis:
    """Stands in for Polis's database. Subjects are 'subject-<participant id>'."""

    def __init__(self, *, remaining=None, voted=None, down=False):
        self.remaining = remaining or {}      # participant id -> statements left
        self.answered = voted or {}           # participant id -> phase-6 statement ids
        self.down = down
        self.asked = []                       # (lookup, polis id) per query

    @staticmethod
    def subject(participant, conversation):
        return f'subject-{participant.id}'

    def progress(self, polis_id, subjects):
        self.asked.append(('progress', polis_id))
        if self.down:
            return None
        return {f'subject-{person_id}': {'total': left + 2, 'voted': 2, 'remaining': left}
                for person_id, left in self.remaining.items()
                if f'subject-{person_id}' in subjects}

    def voted(self, polis_id, subjects):
        self.asked.append(('voted', polis_id))
        if self.down:
            return None
        return {f'subject-{person_id}': set(tids) for person_id, tids in self.answered.items()
                if f'subject-{person_id}' in subjects}

    def left(self, conversation, participants, subject=None, hidden=frozenset()):
        return updates_download.statements_left(
            conversation, participants, subject=subject or self.subject,
            progress=self.progress, voted=self.voted, hidden=lambda _: {conversation.polis_id: hidden})


def _featured(conv, n, *, phase6_id, confirmed=True, text='A statement'):
    item = FeaturedStatement(conversation_id=conv.id, polis_statement_id=n,
                             statement_text=text, confirmed_by_admin=confirmed,
                             phase6_polis_statement_id=phase6_id)
    db.session.add(item)
    db.session.commit()
    return item


def _informed(slug):
    conv = _conversation(slug, phase_informed_voting=True,
                         phase6_polis_conversation_id=f'{slug}-p6')
    _featured(conv, 1, phase6_id=11)
    _featured(conv, 2, phase6_id=12)
    _featured(conv, 3, phase6_id=None)                      # cannot be answered yet
    _featured(conv, 4, phase6_id=14, confirmed=False)       # not on anyone's screen
    _featured(conv, 5, phase6_id=15, text='')
    return conv


def test_while_statements_can_be_answered_the_count_is_poliss_count(app):
    conv = _conversation('open', phase_submission=True)
    done, busy, no_answer = _person('Done'), _person('Busy'), _person('No Answer')
    polis = Polis(remaining={done.id: 0, busy.id: 7})
    assert polis.left(conv, [done, busy, no_answer]) == {done.id: 0, busy.id: 7}
    assert polis.asked == [('progress', conv.polis_id)]     # one lookup for everyone


def test_in_the_informed_phase_the_featured_statements_are_counted(app):
    conv = _informed('informed')
    done, half, fresh = _person('Done'), _person('Half'), _person('Fresh')
    # 99: a vote on a statement that is on nobody's screen takes nothing off the count.
    polis = Polis(voted={done.id: {11, 12}, half.id: {12, 14, 99}, fresh.id: set()})
    assert polis.left(conv, [done, half, fresh]) == {done.id: 0, half.id: 1, fresh.id: 2}
    # That phase's own Polis conversation, not the first round's (#690).
    assert polis.asked == [('voted', 'informed-p6')]
    assert polis.left(conv, [done, half, fresh], hidden={1}) == {done.id: 0, half.id: 0, fresh.id: 1}


@pytest.mark.parametrize('voted', [set(), {11}, {12, 14}, {11, 12, 15, 99}])
def test_the_informed_count_is_the_count_on_the_persons_own_screen(app, voted):
    conv = _informed('screen')
    person = _person('Someone')
    joined = _join(conv, person, 'quiet-egret')
    screen = build_informed_voting_state(
        conversation_id=conv.id, participation=joined,
        participant_payload={'votes': sorted(voted)})['progress']
    assert Polis(voted={person.id: voted}).left(conv, [person]) == {
        person.id: screen['remaining']}


def test_without_an_answer_nobody_gets_a_count(app):
    closed, open_ = _conversation('closed'), _conversation('down', phase_submission=True)
    informed = _informed('down-informed')
    person = _person('Someone')
    polis = Polis(remaining={person.id: 0}, voted={person.id: {11, 12}})
    # No phase with statements to answer: nothing is asked, and there is nothing to count.
    assert polis.left(closed, [person]) is None and polis.asked == []
    # Nobody Polis could know by name (no trusted-sub binding): nothing is asked.
    assert polis.left(open_, [person], subject=lambda *_: None) == {} and polis.asked == []
    down = Polis(down=True)
    assert down.left(open_, [person]) == {} and down.left(informed, [person]) == {}


def test_the_csv_has_the_count_and_the_talk_page_list_does_not_look_it_up(app):
    conv = _conversation('counted', phase_submission=True)
    done, busy, no_answer = _person('Done'), _person('Busy'), _person('No Answer')
    for n, person in enumerate([done, busy, no_answer]):
        _join(conv, person, f'pseudonym-{n}', ['email', 'talk'])
    polis = Polis(remaining={done.id: 0, busy.id: 7})
    made = datetime(2026, 12, 16, tzinfo=timezone.utc)
    body = updates_download.build(conv, 'csv', made, polis.left).body
    rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'), newline='')))
    # Never a 0 on a guess: who has no number has the word for it.
    assert {row[0]: row[5] for row in rows[1:]} == {
        'Done': '0', 'Busy': '7', 'No Answer': updates_download.LEFT_ERROR}
    down = Polis(down=True)
    body = updates_download.build(conv, 'csv', made, down.left).body
    rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'), newline='')))
    assert {row[5] for row in rows[1:]} == {updates_download.LEFT_ERROR}
    conv.phase_submission = False               # nothing to count: empty, no lookup
    down.asked.clear()
    body = updates_download.build(conv, 'csv', made, down.left).body
    rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'), newline='')))
    assert {row[5] for row in rows[1:]} == {''} and down.asked == []
    conv.phase_submission = True
    polis.asked.clear()
    updates_download.build(conv, 'talk_list', made, polis.left)
    assert updates_download.counts(conv) == {'email': 3, 'talk': 3}
    assert polis.asked == []


def test_the_download_asks_polis_with_each_persons_subject(client, world, app):
    world['here'].phase_submission = True
    db.session.commit()
    app.config['PARTICIAPI_SUB_SECRET'] = 'sub-secret'
    app.config['POLIS_DATABASE_URL'] = 'postgresql://localhost/polis'
    seen = {}

    def progress(self, polis_id, subjects):
        seen[polis_id] = list(subjects)
        return {subject: {'total': 4, 'voted': 4 - n, 'remaining': n}
                for n, subject in enumerate(sorted(subjects))}

    with patch('app.PolisServerClient.get_statement_progress_for_participants', progress):
        rows = _csv_rows(_fetch(_admin(client, world), world['here'], 'csv'))
    assert sorted(row[5] for row in rows[1:]) == [str(n) for n in range(len(EXPECTED))]
    assert len(set(seen[world['here'].polis_id])) == len(EXPECTED)


def test_the_csv_names_the_consultation_by_its_short_title_when_it_has_one(client, world):
    """#688: the personal mailer fills it into a mail text; guarded like any other cell."""
    world['here'].short_title = '=blocking users'
    db.session.commit()
    rows = _csv_rows(_fetch(_admin(client, world), world['here'], 'csv'))
    assert {row[6] for row in rows[1:]} == {"'=blocking users"}
