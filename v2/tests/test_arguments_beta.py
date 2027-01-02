"""The Arguments beta (#400): an open list of reasons, ticks without a limit, and an order
without numbers. The current version keeps its own tests. Synthetic data only."""

import json
from unittest.mock import patch

import pytest
from flask import g

from app import _attach_report_arguments
from db import (AdminRole, Argument, ArgumentSideState, ArgumentVote, AuditEvent,
                Conversation, FeaturedStatement, Participant, Participation, db)
from services.admin_catalog import duplicate_fields
from services.informed_voting import build_informed_voting_state
from tests.conftest import CONSENTED, _xid, login
from tests.test_published_report_stored import _polis, _publish, _report

BASE = '/api/v1/conversations/test-conv'
REASONS = f'{BASE}/reasons'
WORKSPACE = f'{BASE}/workspace'


def _person(number, conversation=None):
    person = Participant(mw_user_id=1000 + number, mw_username=f'person{number}',
                         xid=_xid(1000 + number))
    db.session.add(person)
    db.session.flush()
    if conversation is not None:
        db.session.add(Participation(**CONSENTED, participant_id=person.id,
                                     conversation_id=conversation.id,
                                     pseudonym=f'calm-otter-{number}'))
    db.session.commit()
    return person


def _staff(conversation, role, number):
    person = _person(number)
    db.session.add(AdminRole(participant_id=person.id, conversation_id=conversation.id, role=role))
    db.session.commit()
    return person


def _reason(featured, body, side='pro', author=None, **kwargs):
    row = Argument(featured_statement_id=featured.id, body=body, side=side,
                   proposer_pseudonym=author, **kwargs)
    db.session.add(row)
    db.session.commit()
    return row


def _tick(reason, people):
    db.session.add_all([ArgumentVote(argument_id=reason.id, participant_id=person.id)
                        for person in people])
    db.session.commit()


@pytest.fixture
def beta(conversation, participant):
    """A running beta with one statement, joined by ``participant``."""
    conversation.argument_vote_method = 'openApproval'
    conversation.phase_argument_mapping = True
    db.session.add(Participation(**CONSENTED, participant_id=participant.id,
                                 conversation_id=conversation.id, pseudonym='quiet-heron'))
    featured = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=4,
                                 statement_text='Meet online.', confirmed_by_admin=True)
    db.session.add(featured)
    db.session.commit()
    return featured


@pytest.fixture(autouse=True)
def _texts():
    with (patch('app._statement_text_map', return_value={}),
          patch('app.PolisServerClient.get_hidden_statement_ids', return_value={})):
        yield


def _get(client, url=REASONS):
    g.pop('participant', None)
    response = client.get(url)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def _side(data, side='pro'):
    return data['featuredStatements'][0]['sides'][side]


def _bodies(data, side='pro'):
    return [item['body'] for item in _side(data, side)['reasons']]


# ── The setting ──────────────────────────────────────────────────────────────

def _feature_url(conversation):
    return f'/api/v1/admin/conversations/{conversation.id}/beta-features/arguments'


def _feature(client, conversation):
    settings = _get(client, f'/api/v1/admin/conversations/{conversation.id}/settings')
    rows = [row for row in settings['betaFeatures'] if row['key'] == 'arguments']
    return rows, settings['capabilities']['edit']


@pytest.mark.parametrize('policy', ['public', 'demo'])
@pytest.mark.parametrize('role', ['organizer', 'site admin'])
def test_organizers_and_site_admins_switch_the_beta_and_each_change_is_audited(
    client, conversation, admin_participant, role, policy,
):
    conversation.access_policy = policy
    db.session.commit()
    login(client, 'adminuser' if role == 'site admin'
          else _staff(conversation, 'organizer', 1).mw_username)
    assert _feature(client, conversation) == (
        [{'key': 'arguments', 'enabled': False, 'changeable': True}], True)

    for enabled, changed in ((True, True), (True, False), (False, True)):
        response = client.put(_feature_url(conversation), json={'enabled': enabled})
        assert response.status_code == 200, response.get_json()
        data = response.get_json()['data']
        assert (data['changed'], data['settings']['betaFeatures'][0]['enabled']) == (changed, enabled)
    events = AuditEvent.query.filter_by(operation='conversation.beta_feature.set').all()
    assert [event.detail for event in events] == [
        {'feature': 'arguments', 'enabled': True}, {'feature': 'arguments', 'enabled': False}]


def test_a_moderator_reads_the_beta_and_may_not_switch_it(client, conversation):
    login(client, _staff(conversation, 'moderator', 1).mw_username)
    assert client.put(_feature_url(conversation), json={'enabled': True}).status_code == 403
    assert _feature(client, conversation) == (
        [{'key': 'arguments', 'enabled': False, 'changeable': True}], False)


@pytest.mark.parametrize('body', [{}, {'enabled': 'yes'}, {'enabled': None}, {'enabled': 1},
                                  {'enabled': True, 'extra': 1}, [True]])
def test_only_on_or_off_is_taken(admin_client, conversation, body):
    assert admin_client.put(_feature_url(conversation), json=body).status_code == 400


def test_an_unknown_feature_is_refused(admin_client, conversation):
    url = _feature_url(conversation).replace('/arguments', '/other')
    assert admin_client.put(url, json={'enabled': True}).status_code == 400


def _closed(conversation):
    conversation.active = False
    conversation.closed_at = conversation.created_at


def _arguments_ran_and_the_round_went_back(conversation):
    db.session.add_all([
        AuditEvent(operation='phase.set', outcome='ok', conversation_id=conversation.id,
                   detail={'active_keys': keys})
        for keys in (['argument_mapping'], ['featured_selection'])
    ])
    conversation.phase_personal_results = True


def _someone_saw_arguments_before_the_log(conversation):
    featured = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=1,
                                 confirmed_by_admin=True)
    db.session.add(featured)
    db.session.flush()
    db.session.add(ArgumentSideState(participant_id=_person(7).id, side='pro',
                                     featured_statement_id=featured.id))


@pytest.mark.parametrize('start', [
    lambda conv: setattr(conv, 'phase_argument_mapping', True),
    lambda conv: setattr(conv, 'phase_cleanup', True),
    lambda conv: setattr(conv, 'phase_informed_voting', True),
    lambda conv: setattr(conv, 'phase_public_results', True),
    _closed,
    _arguments_ran_and_the_round_went_back,
    _someone_saw_arguments_before_the_log,
])
@pytest.mark.parametrize('method, wanted', [('kApproval', True), ('openApproval', False)])
def test_the_beta_is_fixed_once_arguments_has_started(
    admin_client, conversation, start, method, wanted,
):
    conversation.argument_vote_method = method
    start(conversation)
    db.session.commit()
    response = admin_client.put(_feature_url(conversation), json={'enabled': wanted})
    assert response.status_code == 409
    assert response.get_json()['error']['code'] == 'beta_feature_locked'
    db.session.expire_all()
    assert db.session.get(Conversation, conversation.id).argument_vote_method == method
    assert _feature(admin_client, conversation)[0][0]['changeable'] is False
    assert AuditEvent.query.filter_by(operation='conversation.beta_feature.set').count() == 0


def test_explore_and_featured_selection_do_not_fix_the_beta(admin_client, conversation):
    conversation.phase_submission = conversation.phase_personal_results = True
    db.session.commit()
    assert admin_client.put(
        _feature_url(conversation), json={'enabled': True}).status_code == 200


def test_the_beta_stays_on_while_organizers_reasons_are_there(
    admin_client, conversation, beta,
):
    conversation.phase_argument_mapping = False
    reason = _reason(beta, 'No travel.')
    response = admin_client.put(_feature_url(conversation), json={'enabled': False})
    assert response.get_json()['error']['code'] == 'organizer_reasons_present'
    db.session.delete(db.session.get(Argument, reason.id))
    db.session.commit()
    assert admin_client.put(
        _feature_url(conversation), json={'enabled': False}).status_code == 200


def test_a_duplicate_starts_on_the_current_version(conversation):
    conversation.argument_vote_method = 'openApproval'
    assert 'argument_vote_method' not in duplicate_fields(conversation, access_policy='public')


# ── The two versions do not answer for each other ────────────────────────────

def test_each_version_refuses_the_other_ones_requests(auth_client, conversation, beta):
    reason = _reason(beta, 'No travel.')
    fs = f'{BASE}/featured-statements/{beta.id}'
    current = [('get', f'{BASE}/arguments', None), ('put', f'{fs}/contributions/pro/skip', None),
               ('put', f'{BASE}/arguments/{reason.id}/priority', {'selected': True})]
    new = [('get', REASONS, None), ('put', f'{REASONS}/{reason.id}', {'selected': True}),
           ('put', f'{fs}/reasons-done', None)]

    def answers(requests):
        return [getattr(auth_client, method)(url, json=body).status_code
                for method, url, body in requests]

    assert answers(current) == [409, 409, 409]
    assert ArgumentVote.query.count() == ArgumentSideState.query.count() == 0
    assert answers(new) == [200, 200, 200]
    conversation.argument_vote_method = 'kApproval'
    db.session.commit()
    assert answers(new) == [409, 409, 409]


def test_the_workspace_names_the_beta_and_links_its_list(auth_client, conversation, beta):
    data = _get(auth_client, WORKSPACE)
    assert data['argumentsVersion'] == 'beta'
    assert data['links']['arguments'] == REASONS
    conversation.argument_vote_method = 'kApproval'
    db.session.commit()
    data = _get(auth_client, WORKSPACE)
    assert 'argumentsVersion' not in data
    assert data['links']['arguments'] == f'{BASE}/arguments'


# ── Reading, ticking, adding, finishing ──────────────────────────────────────

def test_reasons_are_visible_at_once_and_reading_stores_nothing(auth_client, beta):
    _reason(beta, 'No travel.')
    _reason(beta, 'Less contact.', side='con')
    data = _get(auth_client)
    assert (_bodies(data), _bodies(data, 'con')) == (['No travel.'], ['Less contact.'])
    assert _side(data)['reasons'][0]['capabilities']['tick'] is True
    assert ArgumentSideState.query.count() == 0


def test_most_ticks_first_and_the_newest_first_when_tied(auth_client, conversation, beta):
    old, middle, new = (_reason(beta, text) for text in ('old', 'middle', 'new'))
    people = [_person(number, conversation) for number in range(3)]
    assert _bodies(_get(auth_client)) == ['new', 'middle', 'old']
    _tick(old, people[:2])
    _tick(middle, people[:1])
    assert _bodies(_get(auth_client)) == ['old', 'middle', 'new']
    _tick(new, people[:1])
    assert _bodies(_get(auth_client)) == ['old', 'new', 'middle']


def test_any_number_of_ticks_and_unticking(auth_client, participant, beta):
    reasons = [_reason(beta, f'Reason {number}') for number in range(5)]
    for reason in [*reasons, reasons[0]]:
        response = auth_client.put(f'{REASONS}/{reason.id}', json={'selected': True})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['data'] == {
            'reasonId': reason.id, 'selected': True, 'statementComplete': True}
    assert ArgumentVote.query.filter_by(participant_id=participant.id).count() == 5
    for reason in [*reasons, reasons[0]]:
        data = auth_client.put(f'{REASONS}/{reason.id}', json={'selected': False}).get_json()['data']
    assert data['statementComplete'] is False
    assert ArgumentVote.query.count() == 0


def test_an_own_reason_can_be_ticked_and_is_not_ticked_by_itself(auth_client, beta):
    response = auth_client.post(f'{BASE}/featured-statements/{beta.id}/arguments',
                                json={'side': 'pro', 'body': 'No travel.'})
    assert response.status_code == 201
    assert response.get_json()['data']['links']['arguments'] == REASONS
    side = _side(_get(auth_client))
    own = side['reasons'][0]
    assert (own['own'], own['selected'], own['capabilities']['flag']) == (True, False, False)
    assert side['canAdd'] is False
    assert _side(_get(auth_client), 'con')['canAdd'] is True
    assert auth_client.put(
        f'{REASONS}/{own["id"]}', json={'selected': True}).status_code == 200


def test_a_hidden_reason_is_gone_for_participants_and_cannot_be_ticked(
    client, conversation, participant, beta,
):
    hidden = _reason(beta, 'Rude.', hidden=True)
    _reason(beta, 'No travel.')
    _tick(hidden, [_person(1)])
    login(client, participant.mw_username)
    assert _bodies(_get(client)) == ['No travel.']
    assert client.put(f'{REASONS}/{hidden.id}', json={'selected': True}).status_code == 404
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                             role='moderator'))
    db.session.commit()
    assert _bodies(_get(client)) == ['No travel.', 'Rude.']


def test_a_reason_of_another_consultation_is_not_found(auth_client, beta):
    other = Conversation(slug='other', polis_id='other12345', title='Other', active=True,
                         access_policy='public')
    db.session.add(other)
    db.session.flush()
    featured = FeaturedStatement(conversation_id=other.id, polis_statement_id=4,
                                 confirmed_by_admin=True)
    db.session.add(featured)
    db.session.flush()
    reason = _reason(featured, 'Elsewhere.')
    assert auth_client.put(f'{REASONS}/{reason.id}', json={'selected': True}).status_code == 404
    assert auth_client.put(
        f'{BASE}/featured-statements/{featured.id}/reasons-done').status_code == 404


def _finish_by_tick(client, featured):
    reason = _reason(featured, 'No travel.')
    return client.put(f'{REASONS}/{reason.id}', json={'selected': True})


def _finish_by_adding(client, featured):
    return client.post(f'{BASE}/featured-statements/{featured.id}/arguments',
                       json={'side': 'con', 'body': 'Less contact.'})


def _finish_by_saying_so(client, featured):
    url = f'{BASE}/featured-statements/{featured.id}/reasons-done'
    assert client.put(url).status_code == 200
    return client.put(url)


@pytest.mark.parametrize('finish', [_finish_by_tick, _finish_by_adding, _finish_by_saying_so])
def test_a_tick_a_reason_or_saying_so_finishes_a_statement(auth_client, beta, finish):
    def card():
        return json.dumps(_get(auth_client, '/api/v1/conversations'))

    assert _get(auth_client)['progress']['completed'] == 0
    assert '"tasks": {"reasons": 1}' in card()
    assert finish(auth_client, beta).status_code in (200, 201)
    data = _get(auth_client)
    assert data['progress'] == {'completed': 1, 'total': 1, 'allDone': True,
                                'currentFeaturedStatementId': beta.id}
    assert data['featuredStatements'][0]['complete'] is True
    assert '"reasons"' not in card()


def test_practice_asks_for_the_consent_first(auth_client, conversation, beta):
    reason = _reason(beta, 'No travel.')
    Participation.query.update({'consent_at': None, 'consent_version': None})
    db.session.commit()
    for url, body in ((f'{REASONS}/{reason.id}', {'selected': True}),
                      (f'{BASE}/featured-statements/{beta.id}/reasons-done', None)):
        response = auth_client.put(url, json=body)
        assert response.get_json()['error']['code'] == 'consent_required'
    assert ArgumentVote.query.count() == ArgumentSideState.query.count() == 0


# ── What may never leave while the step runs ─────────────────────────────────

def test_the_payload_does_not_change_with_the_number_of_ticks(
    auth_client, conversation, beta,
):
    first, second = _reason(beta, 'A'), _reason(beta, 'B')
    people = [_person(number, conversation) for number in range(9)]
    _tick(second, people[:1])
    before = _get(auth_client)
    _tick(second, people[1:])
    _tick(first, people[:7])
    assert _get(auth_client) == before
    assert set(_side(before)['reasons'][0]) == {
        'id', 'body', 'own', 'selected', 'hidden', 'capabilities'}


def test_informed_cards_hold_the_counts_back_only_while_the_beta_runs(
    conversation, participant, beta,
):
    beta.phase6_polis_statement_id = 1
    _tick(_reason(beta, 'No travel.'), [_person(1), _person(2)])
    participation = Participation.query.filter_by(participant_id=participant.id).one()

    def votes(**kwargs):
        state = build_informed_voting_state(conversation_id=conversation.id,
                                            participation=participation,
                                            participant_payload={}, **kwargs)
        return state['cards'][0]['arguments']['for'][0]['helpfulVotes']

    assert votes(withhold_helpful_votes=True) is None
    assert votes() == 2


@pytest.mark.parametrize('method, running, withheld', [
    ('openApproval', True, True), ('openApproval', False, False), ('kApproval', True, False)])
def test_the_informed_read_asks_for_that(
    auth_client, conversation, beta, method, running, withheld,
):
    conversation.argument_vote_method = method
    conversation.phase_argument_mapping = running
    conversation.phase_informed_voting = True
    conversation.phase6_polis_conversation_id = 'p6roundabc'
    db.session.commit()
    with (patch('app._phase6_gateway') as gateway, patch('app._save_phase6_gateway'),
          patch('app.build_informed_voting_state', return_value={}) as build):
        gateway.return_value[0].read_participant.return_value = {}
        gateway.return_value = (gateway.return_value[0], 'key', {})
        _get(auth_client, f'{BASE}/informed-voting')
    assert build.call_args.kwargs['withhold_helpful_votes'] is withheld
    assert build.call_args.kwargs['newest_first'] is (method == 'openApproval')


def test_participants_get_no_sign_of_the_organizers_reasons(
    auth_client, conversation, participant, beta,
):
    author = _person(1, conversation)
    reason = _reason(beta, 'No travel.', author='calm-otter-1')
    pages = (REASONS, f'{BASE}/about', f'{BASE}/moderation-log', WORKSPACE, f'{BASE}/outputs/argument-map')

    def read():
        with patch('app.PolisServerClient.get_polis_stats', return_value={}):
            return [_get(auth_client, url) for url in pages]

    read()  # The first visit puts the consultation's space in the session.
    written = read()
    db.session.get(Argument, reason.id).proposer_pseudonym = None
    db.session.commit()
    assert read() == written
    # The number of writers beside the number of reasons would show the difference.
    about = written[1]['statistics']
    assert about['arguments'] == 1 and 'argumentContributors' not in about
    assert author.mw_username not in json.dumps(written)


def test_the_current_version_keeps_its_about_figures(auth_client, conversation, beta):
    conversation.argument_vote_method = 'kApproval'
    _reason(beta, 'Seeded.')
    with patch('app.PolisServerClient.get_polis_stats', return_value={}):
        about = _get(auth_client, f'{BASE}/about')['statistics']
    assert about['arguments'] == 0 and 'argumentContributors' in about


# ── The organizers' reasons ──────────────────────────────────────────────────

def _admin_reasons(conversation, featured):
    return f'/api/v1/admin/conversations/{conversation.id}/featured-selections/{featured.id}/reasons'


@pytest.mark.parametrize('running', [False, True])
def test_an_organizer_adds_a_reason_that_staff_lists_mark(client, conversation, beta, running):
    conversation.phase_argument_mapping = running
    db.session.commit()
    login(client, _staff(conversation, 'organizer', 1).mw_username)
    url = _admin_reasons(conversation, beta)
    featured = f'/api/v1/admin/conversations/{conversation.id}/featured-statements'
    with patch('app.PolisServerClient.get_featured_candidates', return_value=[]):
        assert _get(client, featured)['capabilities']['addReasons'] is True
        first = client.post(url, json={'side': 'pro', 'body': ' No travel. '})
        again = client.post(url, json={'side': 'pro', 'body': 'No travel.'})
        second = client.post(url, json={'side': 'pro', 'body': 'More time zones.'})
        rows = _get(client, featured)['selected'][0]['arguments']
    assert [first.status_code, again.status_code, second.status_code] == [201, 200, 201]
    assert again.get_json()['data'] == {
        'argumentId': first.get_json()['data']['argumentId'], 'created': False}
    assert [(row['body'], row['byOrganizers'], row['proposerPseudonym']) for row in rows] == [
        ('No travel.', True, None), ('More time zones.', True, None)]
    events = AuditEvent.query.filter_by(operation='argument.add').all()
    assert [event.target_id for event in events] == [
        str(first.get_json()['data']['argumentId']), str(second.get_json()['data']['argumentId'])]
    assert 'travel' not in json.dumps([event.detail for event in events])
    log = _get(client, f'/api/v1/admin/conversations/{conversation.id}/audit')
    assert 'argument.add' in json.dumps(log)


def test_a_moderator_may_not_add_reasons(client, conversation, beta):
    login(client, _staff(conversation, 'moderator', 1).mw_username)
    response = client.post(_admin_reasons(conversation, beta), json={'side': 'pro', 'body': 'x'})
    assert response.status_code == 403
    with patch('app.PolisServerClient.get_featured_candidates', return_value=[]):
        data = _get(client, f'/api/v1/admin/conversations/{conversation.id}/featured-statements')
    assert 'addReasons' not in data['capabilities']


@pytest.mark.parametrize('change', [
    {'argument_vote_method': 'kApproval'},
    {'phase_argument_mapping': False, 'phase_cleanup': True},
    {'phase_argument_mapping': False, 'active': False, 'phase_cleanup': True},
])
def test_no_reasons_in_the_current_version_or_after_arguments(
    admin_client, conversation, beta, change,
):
    for field, value in change.items():
        setattr(conversation, field, value)
    db.session.commit()
    response = admin_client.post(
        _admin_reasons(conversation, beta), json={'side': 'pro', 'body': 'Late.'})
    assert response.status_code == 409
    assert Argument.query.count() == 0


@pytest.mark.parametrize('body', [{'side': 'pro'}, {'side': 'up', 'body': 'x'},
                                  {'side': 'pro', 'body': ' '}, {'side': 'pro', 'body': 'x' * 281}])
def test_an_organizers_reason_follows_the_text_rules(admin_client, conversation, beta, body):
    assert admin_client.post(_admin_reasons(conversation, beta), json=body).status_code == 400


# ── The report ───────────────────────────────────────────────────────────────

def _published(admin_client, conversation, *, people, method='openApproval'):
    """One statement: an organizers' reason everybody ticked, a participant's one person
    ticked, and a hidden one, which counts nowhere."""
    conversation.argument_vote_method = method
    featured = FeaturedStatement(conversation_id=conversation.id, polis_statement_id=3,
                                 statement_text='Three', confirmed_by_admin=True)
    db.session.add(featured)
    db.session.commit()
    own = _reason(featured, 'Written.', author='calm-otter-0')
    seeded = _reason(featured, 'Seeded.')
    hidden = _reason(featured, 'Hidden.', hidden=True)
    voters = [_person(number, conversation) for number in range(people)]
    _tick(seeded, voters)
    _tick(own, voters[:1])
    _tick(hidden, [*voters, _person(90)])
    statements = patch('app.PolisServerClient.get_statements', return_value=(
        [], [{'tid': tid, 'txt': text} for tid, text in ((1, 'One'), (2, 'Two'), (3, 'Three'))], []))
    with patch('tests.test_published_report_stored._polis', side_effect=lambda *a: _with(statements)):
        _publish(admin_client, conversation)


def _with(extra):
    stack = _polis()
    stack.enter_context(extra)
    return stack


def _three(report):
    return next(row for row in report['statements'] if row['statementId'] == 3)


def test_the_report_gives_numbers_from_the_floor_and_marks_the_organizers_reasons(
    app, admin_client, conversation,
):
    _published(admin_client, conversation, people=10)
    report = _report(admin_client)
    assert report['argumentsVersion'] == 'beta'
    assert _three(report)['arguments'] == {'for': ['Seeded.', 'Written.'], 'against': []}
    assert _three(report)['argumentDetails'] == {
        'tickedBy': 10,
        'for': [{'ticks': 10, 'few': False, 'byOrganizers': True},
                {'ticks': None, 'few': True, 'byOrganizers': False}],
        'against': [],
    }
    # The stored copy answers: later ticks change nothing.
    ArgumentVote.query.delete()
    db.session.commit()
    assert _three(_report(admin_client)) == _three(report)
    # Everyone reads that it was a trial; the reasons stay out of the public report.
    public = _report(app.test_client())
    assert public['argumentsVersion'] == 'beta'
    assert not any('argumentDetails' in row or 'arguments' in row for row in public['statements'])


def test_below_the_floor_the_report_keeps_the_order_and_no_number(admin_client, conversation):
    _published(admin_client, conversation, people=9)
    details = _three(_report(admin_client))['argumentDetails']
    assert details['tickedBy'] is None
    assert [(item['ticks'], item['few']) for item in details['for']] == [(None, False)] * 2


@pytest.mark.parametrize('method, order', [
    ('openApproval', ['top', 'new', 'old']), ('kApproval', ['top', 'old', 'new'])])
def test_ties_go_to_the_newest_in_the_beta_and_a_count_from_five_is_exact(
    conversation, participant, beta, method, order,
):
    conversation.argument_vote_method = method
    beta.phase6_polis_statement_id = 1
    people = [_person(number) for number in range(12)]
    for text, ticks in (('old', 4), ('new', 4), ('top', 5)):
        _tick(_reason(beta, text), people[:ticks])
    # Enough people on the other side to pass the floor for the statement.
    _tick(_reason(beta, 'other', side='con'), people)
    newest_first = method == 'openApproval'
    row = {'fs_id': beta.id}
    _attach_report_arguments({'statements': [row]}, per_side=None, beta=newest_first, details=True)
    assert row['arguments']['pro'] == order
    assert [(item['ticks'], item['few']) for item in row['argument_details']['for']] == [
        (5, False), (None, True), (None, True)]
    state = build_informed_voting_state(
        conversation_id=conversation.id, participant_payload={}, newest_first=newest_first,
        participation=Participation.query.filter_by(participant_id=participant.id).one())
    assert [item['body'] for item in state['cards'][0]['arguments']['for']] == order


def test_a_report_on_the_current_version_is_as_before(admin_client, conversation):
    _published(admin_client, conversation, people=10, method='kApproval')
    report = _report(admin_client)
    assert 'argumentsVersion' not in report
    assert 'argumentDetails' not in _three(report)
    assert _three(report)['arguments'] == {'for': ['Seeded.', 'Written.'], 'against': []}
