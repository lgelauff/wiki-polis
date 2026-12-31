"""The published report is stored at publication and served from that copy (#759).

Structural only: later moderation does not move the published report; only a site admin
can regenerate it, which replaces the copy, dates it and is logged; a report without a
copy is computed live as before; and what belongs to one reader is added per request.
"""

from contextlib import ExitStack
from unittest.mock import patch

from flask import g

from db import AuditEvent, Participation, PublishedReport, db
from services.results_report import report_takes_own_explore_answers
from tests.conftest import login

CONFIRMED = [
    'cleanup_reviewed_results', 'cleanup_moderated_flagged',
    'cleanup_reviewed_exclusions', 'cleanup_report_intro',
]
COUNTS = {1: {'n_agree': 9, 'n_disagree': 2, 'n_pass': 1, 'n_voters': 12},
          2: {'n_agree': 3, 'n_disagree': 8, 'n_pass': 1, 'n_voters': 12}}
# The same statements after more moderation and votes: what a live report would now show.
LATER = {1: {'n_agree': 2, 'n_disagree': 9, 'n_pass': 1, 'n_voters': 12},
         2: {'n_agree': 3, 'n_disagree': 8, 'n_pass': 1, 'n_voters': 12}}
RESULTS = '/api/v1/conversations/test-conv/results'
REGENERATE = '/api/v1/conversations/test-conv/results/regeneration'


def _polis(counts=COUNTS):
    stack = ExitStack()
    for name, value in {
        'get_statements': ([], [{'tid': 1, 'txt': 'One'}, {'tid': 2, 'txt': 'Two'}], []),
        'get_round_vote_counts': counts,
        'get_round_participant_count': 12,
        'get_round_opinion_math': None,
        'set_vis_type': True,
    }.items():
        stack.enter_context(patch(f'app.PolisServerClient.{name}', return_value=value))
    return stack


def _publish(admin_client, conversation):
    """An Explore-only route in its Report phase, published by a site admin."""
    from db import FeaturedStatement
    conversation.phase_route = 'no_informed_vote'
    conversation.phase_public_results = True
    db.session.add_all([
        FeaturedStatement(conversation_id=conversation.id, polis_statement_id=tid,
                          statement_text=text, confirmed_by_admin=True)
        for tid, text in ((1, 'One'), (2, 'Two'))
    ])
    db.session.commit()
    with _polis():
        response = admin_client.post(
            f'/api/v1/admin/conversations/{conversation.id}/publication',
            json={'confirmedPreconditionIds': CONFIRMED},
        )
    assert response.status_code == 201, response.get_json()


def _tallies(report):
    return [statement['initial'] for statement in report['statements']]


def _report(client, counts=COUNTS):
    g.pop('participant', None)   # the test's app context outlives one request
    with _polis(counts):
        response = client.get(RESULTS)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def test_publication_stores_the_report_and_later_moderation_leaves_it(admin_client, conversation):
    _publish(admin_client, conversation)
    assert PublishedReport.query.filter_by(conversation_id=conversation.id).count() == 1
    published = _report(admin_client)
    assert published['frozen'] is True and 'regeneratedAt' not in published
    assert _report(admin_client, LATER) == published


def test_a_site_admin_regenerates_from_current_data_and_it_is_logged(admin_client, conversation):
    _publish(admin_client, conversation)
    published = _report(admin_client)
    assert published['links']['regenerate'] == REGENERATE
    with _polis(LATER):
        response = admin_client.post(REGENERATE)
    assert response.status_code == 200, response.get_json()
    regenerated = response.get_json()['data']
    assert regenerated['regeneratedAt'] and regenerated['closedAt'] == published['closedAt']
    assert _tallies(regenerated) != _tallies(published)
    assert _report(admin_client, COUNTS) == regenerated
    events = AuditEvent.query.filter_by(operation='report.regenerate').all()
    assert [(event.conversation_id, event.outcome) for event in events] == [(conversation.id, 'ok')]
    with _polis():
        log = admin_client.get('/api/v1/conversations/test-conv/moderation-log').get_json()['data']
    assert [event['action'] for event in log['events']] == ['ReportRegenerated']


def test_only_site_admins_regenerate(app, admin_client, conversation, participant):
    _publish(admin_client, conversation)
    from db import AdminRole
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                             role='organizer'))
    db.session.commit()
    organizer = app.test_client()
    login(organizer, 'testuser')
    assert 'regenerate' not in _report(organizer)['links']
    with _polis(LATER):
        g.pop('participant', None)
        assert organizer.post(REGENERATE).status_code == 403
        g.pop('participant', None)
        assert app.test_client().post(REGENERATE).status_code == 401
    assert AuditEvent.query.filter_by(operation='report.regenerate').count() == 0


def test_regeneration_needs_a_published_report(admin_client, conversation):
    with _polis():
        assert admin_client.post(REGENERATE).status_code == 409


def test_without_a_stored_copy_the_report_is_live_until_regenerated(admin_client, conversation):
    _publish(admin_client, conversation)
    PublishedReport.query.delete()
    db.session.commit()
    live = _report(admin_client)
    assert live['frozen'] is False and 'regenerate' in live['links']
    assert live['organizes'] is True
    assert _tallies(_report(admin_client, LATER)) != _tallies(live)
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    assert _report(admin_client, COUNTS)['frozen'] is True


def test_a_failed_copy_leaves_the_publication_and_a_live_report(admin_client, conversation):
    with patch('app._build_published_report_copies', side_effect=RuntimeError('down')):
        _publish(admin_client, conversation)
    assert conversation.closed_at is not None
    assert PublishedReport.query.count() == 0
    assert _report(admin_client)['frozen'] is False


def test_each_reader_gets_their_own_view_of_the_copy(app, admin_client, conversation, participant):
    _publish(admin_client, conversation)
    stored = PublishedReport.query.one()
    # A stand-in for the organizers' per-group table, which these statements do not have.
    stored.full_payload = {**stored.full_payload, 'metaStatementsByGroup': {'status': 'withheld'}}
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='blue heron'))
    db.session.commit()

    organizer_view = _report(admin_client)
    assert 'metaStatementsByGroup' in organizer_view
    assert organizer_view['viewer']['participating'] is False

    joined = app.test_client()
    login(joined, 'testuser')
    participant_view = _report(joined)
    assert 'metaStatementsByGroup' not in participant_view
    assert participant_view['viewer'] == {**participant_view['viewer'],
                                          'participating': True, 'pseudonym': 'blue heron'}
    assert 'regenerate' not in participant_view['links']
    assert participant_view['moderation']['excludedStatements'] is not None

    public_view = _report(app.test_client())
    assert 'metaStatementsByGroup' not in public_view
    assert public_view['moderation']['excludedStatements'] is None
    assert public_view['frozen'] is True and public_view['viewer']['participating'] is False
    # Stored: no "still live" note for anyone.
    assert 'organizes' not in organizer_view


def _publish_then_regenerate(admin_client, conversation):
    _publish(admin_client, conversation)
    first = _report(admin_client)
    with _polis(LATER):
        g.pop('participant', None)
        assert admin_client.post(REGENERATE).status_code == 200
    return first


def test_regeneration_preserves_the_original_version_and_date(admin_client, conversation):
    first = _publish_then_regenerate(admin_client, conversation)
    assert first['earlierVersions'] == []
    versions = PublishedReport.query.order_by(PublishedReport.id).all()
    assert len(versions) == 2
    current = _report(admin_client)
    assert _tallies(current) != _tallies(first)
    [earlier] = current['earlierVersions']
    assert earlier['id'] == versions[0].id
    assert earlier['link'] == f'/c/test-conv/report?version={versions[0].id}'

    g.pop('participant', None)
    archived = admin_client.get(f'{RESULTS}/versions/{versions[0].id}').get_json()['data']
    assert archived['version'] == {'builtAt': earlier['builtAt'], 'current': False}
    assert _tallies(archived) == _tallies(first)
    g.pop('participant', None)
    assert admin_client.get(f'{RESULTS}/versions/{versions[1].id}').get_json()['data'][
        'version']['current'] is True
    g.pop('participant', None)
    assert admin_client.get(f'{RESULTS}/versions/999').status_code == 404


def test_readers_can_open_dated_versions_without_personal_overlays(
    app, admin_client, conversation, participant,
):
    from db import ACCOUNT_KIND_VOUCHER, AdminRole, Conversation, Participant

    _publish_then_regenerate(admin_client, conversation)
    [earlier] = _report(admin_client)['earlierVersions']
    del earlier['withdraw']   # site admins only (tests/test_report_version_withdrawal.py)
    other = Conversation(slug='other', polis_id='other123', title='Other',
                         active=False, closed_at=conversation.closed_at)
    db.session.add(other)
    db.session.flush()
    voucher = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=other.id, xid='v' * 64)
    db.session.add_all([voucher, Participation(participant_id=participant.id,
                                               conversation_id=conversation.id,
                                               pseudonym='blue heron')])
    db.session.commit()
    joined = app.test_client()
    login(joined, 'testuser')
    code = app.test_client()
    with code.session_transaction() as session:
        session['xid'] = voucher.xid
    url = f"{RESULTS}/versions/{earlier['id']}"

    def read_version(client):
        [listed] = _report(client)['earlierVersions']
        assert ('withdraw' in listed) == (client is admin_client)
        assert {key: listed[key] for key in earlier} == earlier
        g.pop('participant', None)
        response = client.get(url)
        assert response.status_code == 200
        return response.get_json()['data']

    archived = read_version(admin_client)
    public = read_version(app.test_client())
    assert public['version'] == archived['version']
    assert public['moderation']['excludedStatements'] is None
    assert _tallies(public)[0]['counts'] is None
    assert _tallies(archived)[0]['counts'] is not None
    assert public['viewer'] == {'participating': False, 'pseudonym': None, 'revealState': None}
    assert 'regenerate' not in public['links']
    assert read_version(code) == read_version(joined) == public
    role = AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                     role='moderator')
    db.session.add(role)
    db.session.commit()
    assert read_version(joined) == public
    role.role = 'organizer'
    db.session.commit()
    assert read_version(joined) == archived
    g.pop('participant', None)
    anonymous = joined.get(f'{RESULTS}?anon=1').get_json()['data']
    assert anonymous['earlierVersions'][0]['link'] == earlier['link'] + '&anon=1'
    version = joined.get(f'{url}?anon=1').get_json()['data']
    assert version['links']['self'] == url + '?anon=1'
    assert version['links']['conversation'].endswith('/report?anon=1')
    assert version == {**public, 'links': version['links']}
    assert archived['viewer'] == public['viewer']
    assert 'regenerate' not in archived['links']
    g.pop('participant', None)
    assert joined.get(url.replace('test-conv', 'other')).status_code == 404


def test_versions_require_publication_and_supported_cohorts(app, admin_client, conversation):
    _publish_then_regenerate(admin_client, conversation)
    first = PublishedReport.query.order_by(PublishedReport.id).first()
    url = f'{RESULTS}/versions/{first.id}'
    public = app.test_client()
    g.pop('participant', None)
    conversation.report_filter_snapshot = {'explore_filter': {'excluded_pids': [2]}}
    db.session.commit()
    assert public.get(url).status_code == 503
    conversation.report_filter_snapshot = {'excluded_pids': []}
    first.full_payload = {**first.full_payload, 'moderation': {'excludedParticipants': 1}}
    db.session.commit()
    assert public.get(url).status_code == 503
    conversation.closed_at = None
    db.session.commit()
    assert public.get(url).status_code == 404
    g.pop('participant', None)
    assert admin_client.get(url).status_code == 404


def test_a_live_report_tells_its_organizers_only(app, admin_client, conversation, participant):
    _publish(admin_client, conversation)
    PublishedReport.query.delete()
    from db import AdminRole
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                             role='organizer'))
    db.session.commit()
    organizer = app.test_client()
    login(organizer, 'testuser')
    assert _report(organizer)['organizes'] is True
    assert 'organizes' not in _report(app.test_client())


def test_the_stored_copy_lists_the_statements_saved_at_publication(
    app, admin_client, conversation, monkeypatch,
):
    """#759 with #760: on a route without an informed vote the stored copy lists exactly
    the statements saved in the snapshot at publication, even when a cached read of the
    Explore statements from just before is still warm."""
    import app as app_module
    from db import FeaturedStatement
    monkeypatch.setattr(app_module, '_PHASE6_AGG_TTL', 300.0)
    one_two = [{'tid': 1, 'txt': 'One'}, {'tid': 2, 'txt': 'Two'}]
    conversation.phase_route = 'no_informed_vote'
    conversation.phase_public_results = True
    db.session.add(FeaturedStatement(conversation_id=conversation.id, polis_statement_id=1,
                                     statement_text='One', confirmed_by_admin=True))
    db.session.commit()
    try:
        # Read (and cached) before statement 3 was written and approved.
        with patch('app.PolisServerClient.get_statements', return_value=([], one_two, [])):
            assert set(app_module._explore_statement_texts(conversation)['all']) == {1, 2}
        counts = {**COUNTS, 3: {'n_agree': 5, 'n_disagree': 5, 'n_pass': 2, 'n_voters': 12}}
        with _polis(counts), patch('app.PolisServerClient.get_statements',
                                   return_value=([], [*one_two, {'tid': 3, 'txt': 'Three'}], [])):
            response = admin_client.post(
                f'/api/v1/admin/conversations/{conversation.id}/publication',
                json={'confirmedPreconditionIds': CONFIRMED},
            )
        assert response.status_code == 201, response.get_json()
        assert conversation.report_filter_snapshot['listed_tids'] == [1, 2, 3]
        stored = PublishedReport.query.one()
        for copy in (stored.full_payload, stored.public_payload):
            assert [row['statementId'] for row in copy['statements']] == [1, 2, 3]
            assert [row['featuredStatementId'] is not None
                    for row in copy['statements']] == [True, False, False]
        # Later moderation in Polis leaves the served report as stored.
        with patch('app.PolisServerClient.get_statements',
                   return_value=([], one_two[:1], [{'tid': 3, 'txt': 'Three'}])):
            served = _report(admin_client, counts)
        assert [row['statementId'] for row in served['statements']] == [1, 2, 3]
    finally:
        app_module._invalidate_phase6_results_cache()


def test_correction_after_publication_keeps_the_stored_version_until_regeneration(
    admin_client, conversation,
):
    _publish(admin_client, conversation)
    before = _report(admin_client)
    original = PublishedReport.query.one()
    with _polis():
        response = admin_client.put(
            f'/api/v1/admin/conversations/{conversation.id}/statements/1/text',
            json={'text': 'One.'},
        )
    assert response.status_code == 200
    assert _report(admin_client)['statements'] == before['statements']
    with _polis():
        assert admin_client.post(REGENERATE).status_code == 200
    latest = _report(admin_client)
    row = next(item for item in latest['statements'] if item['statementId'] == 1)
    assert (row['originalStatement'], row['statement']) == ('One', 'One.')
    assert _tallies(latest) == _tallies(before)
    assert original.full_payload['statements'][0]['statement'] == 'One'


def test_bans_keep_the_entire_report_and_public_removal_count(app, admin_client, conversation, participant):
    from db import ConversationBan

    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='quiet-otter'))
    db.session.add(ConversationBan(conversation_id=conversation.id, participant_id=participant.id))
    db.session.commit()
    _publish(admin_client, conversation)
    assert conversation.report_filter_snapshot['excluded_pids'] == []
    full = _report(admin_client)
    assert full['moderation']['excludedParticipants'] == 0
    assert full['participation']['initialRound'] == 12
    assert _tallies(full)[0]['counts']['voters'] == 12
    public = _report(app.test_client())
    assert public['moderation'] == {'excludedParticipants': 0, 'excludedStatements': None}
    assert _tallies(public)[0]['counts'] is None


def test_older_public_copy_uses_its_own_versions_count_without_mutating_the_archive(
    app, admin_client, conversation,
):
    _publish(admin_client, conversation)
    stored = PublishedReport.query.one()
    stored.public_payload = {**stored.public_payload,
                             'moderation': {'excludedParticipants': None, 'excludedStatements': None}}
    db.session.commit()
    assert _report(app.test_client())['moderation']['excludedParticipants'] == 0
    assert stored.public_payload['moderation']['excludedParticipants'] is None

    # A full copy produced from a different cohort cannot support either view.
    stored.full_payload = {**stored.full_payload,
                           'moderation': {'excludedParticipants': 1, 'excludedStatements': 0}}
    db.session.commit()
    for reader, url in [(app.test_client(), RESULTS), (admin_client, RESULTS),
                        (admin_client, f'{RESULTS}/versions/{stored.id}')]:
        g.pop('participant', None)
        response = reader.get(url)
        assert response.status_code == 503
        assert 'data' not in response.get_json()


def test_regeneration_cannot_silently_discard_unsupported_exclusions(admin_client, conversation):
    _publish(admin_client, conversation)
    conversation.report_filter_snapshot = {'excluded_pids': [3]}
    db.session.commit()
    assert admin_client.get(RESULTS).status_code == 503
    assert admin_client.post(REGENERATE).status_code == 503
    assert conversation.report_filter_snapshot == {'excluded_pids': [3]}
    assert PublishedReport.query.count() == 1


def test_anonymous_report_is_the_public_view_even_for_staff_and_joined_readers(
    app, admin_client, conversation, participant,
):
    url = f'{RESULTS}?anon=1'
    assert admin_client.get(url).status_code == 409
    _publish(admin_client, conversation)
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='blue heron'))
    db.session.commit()
    joined = app.test_client()
    login(joined, 'testuser')
    for frozen in (True, False):
        if not frozen:
            PublishedReport.query.delete()
            db.session.commit()
        expected = _report(app.test_client())
        expected['links']['self'] = url
        assert expected['viewer']['pseudonym'] is None
        assert expected['viewer']['participating'] is False
        for reader in (joined, admin_client):
            g.pop('participant', None)
            with _polis():
                response = reader.get(url)
            assert response.status_code == 200
            assert response.get_json()['data'] == expected
            assert 'no-store' in response.headers['Cache-Control']
        assert 'regenerate' in _report(admin_client)['links']
        assert _report(joined)['viewer']['pseudonym'] == 'blue heron'


def test_personal_numbers_are_limited_to_the_joined_readers_current_html(
    app, admin_client, conversation, participant,
):
    from db import Argument, FeaturedStatement
    _publish(admin_client, conversation)
    selection = FeaturedStatement.query.filter_by(polis_statement_id=1).one()
    joined = Participation(conversation=conversation, participant=participant,
                           pseudonym='blue heron', new_stmt_ids=[1])
    other = Argument(featured_statement=selection, body='Other argument', side='pro')
    mine = Argument(featured_statement=selection, body='My argument', side='pro',
                    proposer_pseudonym=joined.pseudonym)
    against = Argument(featured_statement=selection, body='Same wording', side='con',
                       proposer_pseudonym=joined.pseudonym)
    duplicate = Argument(featured_statement=selection, body='Same wording', side='con')
    db.session.add_all([joined, other, mine, against, duplicate])
    db.session.commit()
    with _polis():
        assert admin_client.post(REGENERATE).status_code == 200
    reader = app.test_client()
    login(reader, 'testuser')

    def check_personal():
        report = _report(reader)
        first, second = report['statements']
        assert first['viewerSubmitted'] is True
        assert 'viewerSubmitted' not in second
        assert first['arguments']['for'] == ['Other argument', 'My argument']
        # The unambiguous entry only. Same text on the same side is insufficient.
        assert first['viewerArguments'] == {'for': 1}
        assert 'viewerArguments' not in second
        assert 'blue heron' not in str(report['statements'])

    def unmarked(report):
        assert 'viewerArguments' not in str(report)
        assert 'viewerSubmitted' not in str(report)

    check_personal()
    current = PublishedReport.query.order_by(PublishedReport.id.desc()).first()
    unmarked(current.full_payload)
    unmarked(current.public_payload)
    unmarked(_report(admin_client))
    unmarked(_report(app.test_client()))
    for suffix in ('?anon=1', f'/versions/{current.id}'):
        g.pop('participant', None)
        response = reader.get(RESULTS + suffix)
        assert response.status_code == 200
        unmarked(response.get_json()['data'])

    # The published ranking is immutable. A changed or hidden source gets no mark.
    mine.hidden = True
    db.session.commit()
    assert 'viewerArguments' not in _report(reader)['statements'][0]
    mine.hidden = False
    mine.body = 'Changed elsewhere'
    db.session.commit()
    assert 'viewerArguments' not in _report(reader)['statements'][0]
    mine.body = 'My argument'
    PublishedReport.query.delete()
    db.session.commit()
    shared = {'list': [{'wordings': [{'number': 1, 'seed': False}, {'number': 2, 'seed': False}]}]}
    with patch('app._report_statement_families', return_value=shared):
        check_personal()
        first, second = _report(reader)['statementFamilies']['list'][0]['wordings']
        assert first['viewerSubmitted'] is True and 'viewerSubmitted' not in second
        unmarked(shared)
        unmarked(_report(admin_client))


def _own_choices(report):
    return {row['statementId']: row['viewerChoice'] for row in report['statements']}


def test_a_report_without_an_informed_round_marks_the_readers_own_explore_answers(
    app, admin_client, conversation, participant,
):
    _publish(admin_client, conversation)
    stored = PublishedReport.query.one().full_payload
    db.session.add(Participation(participant_id=participant.id, conversation_id=conversation.id,
                                 pseudonym='quiet-otter'))
    db.session.commit()
    reader = app.test_client()
    login(reader, 'testuser')
    unmarked = {1: None, 2: None}

    with (patch('app._progress_subject', return_value='own-subject'),
          patch('app.PolisServerClient.get_own_votes', return_value={1: -1}) as own):
        marked = _report(reader)
        assert _own_choices(marked) == {1: 'agree', 2: None}
        assert marked['dataAvailability']['personalLens'] is True
        assert own.call_args.args == (conversation.polis_id, 'own-subject', [1, 2])
        assert _tallies(marked) == [row['initial'] for row in stored['statements']]
        own.reset_mock()

        # Someone who did not join, whatever their role, and the anonymous and dated copies.
        version = PublishedReport.query.one().id
        assert _own_choices(_report(admin_client)) == unmarked
        assert _own_choices(_report(app.test_client())) == unmarked
        for path in (f'{RESULTS}?anon=1', f'{RESULTS}/versions/{version}'):
            g.pop('participant', None)
            assert _own_choices(reader.get(path).get_json()['data']) == unmarked
        own.assert_not_called()

        own.return_value = None   # could not be read
        failed = _report(reader)
        assert _own_choices(failed) == unmarked
        assert failed['dataAvailability']['personalLens'] is False

        # Moderation left someone out: the app cannot tell whether that is this reader.
        assert report_takes_own_explore_answers(stored)
        assert not report_takes_own_explore_answers(
            {**stored, 'moderation': {**stored['moderation'], 'excludedParticipants': 1}})

        own.return_value = {1: -1}
        # A report that is still computed live follows the same rule.
        PublishedReport.query.delete()
        db.session.commit()
        live = _report(reader)
        assert live['frozen'] is False and _own_choices(live) == {1: 'agree', 2: None}
