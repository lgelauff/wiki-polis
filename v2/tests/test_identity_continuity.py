"""Rehearse both subject mappings with made-up identities only."""
import json
from unittest.mock import patch

import pytest

from app import _conversation_subject, _derive_xid
from db import Conversation, Participant, Participation, db
from polis_admin import PolisServerClient


def _membership(person, name, second=None):
    conv = Conversation(slug=name, title=name, polis_id=name, phase6_polis_conversation_id=second)
    db.session.add(Participation(participant=person, conversation=conv, pseudonym='alias-' + name))
    db.session.flush()
    return conv


def test_continuity_repeats_both_rounds_without_changing_keys(app, participant):
    app.config['PARTICIAPI_SUB_SECRET'] = 'test-secret'
    participant.xid_key_version = 1
    original = participant.xid
    first = _membership(participant, 'abc123', 'def456')
    other = _membership(participant, 'ghi789')
    db.session.commit()
    new = _derive_xid(f'mw:{participant.mw_user_id}')
    old_a, new_a = (_conversation_subject(x, first) for x in (original, new))
    old_b, new_b = (_conversation_subject(x, other) for x in (original, new))
    assert old_a != old_b and new_a != new_b

    with patch.object(PolisServerClient, 'check_identity_continuity',
                      side_effect=[{'verified': 3}, {'verified': 2, 'missing_alias': 1}]) as check:
        run = app.test_cli_runner()
        good = run.invoke(args=['identity-continuity'])
        assert good.exit_code == 0, good.output
        assert json.loads(good.output)['verified'] == 3
        bad = run.invoke(args=['identity-continuity'])
        assert bad.exit_code == 1
        assert json.loads(bad.output)['blockers'] == 1
        assert all(type(count) is int for count in json.loads(bad.output).values())
        for value in (participant.mw_username, original, new, old_a, new_a, first.slug):
            assert value not in good.output + bad.output
        assert check.call_count == 2
        assert sorted(check.call_args.args[0]) == [
            ('abc123', old_a, new_a), ('def456', old_a, new_a), ('ghi789', old_b, new_b),
        ]
    db.session.expire_all()
    assert participant.xid == original and participant.xid_key_version == 1


def test_no_alias_lookup_for_a_collision_or_an_unconfigured_issuer(app, participant):
    participant.xid_key_version = 1
    _membership(participant, 'abc123')
    db.session.add(Participant(xid=_derive_xid(f'mw:{participant.mw_user_id}')))
    db.session.commit()
    run = app.test_cli_runner()
    with patch.object(PolisServerClient, 'check_identity_continuity') as check:
        app.config['PARTICIAPI_SUB_SECRET'] = ''
        assert run.invoke(args=['identity-continuity']).exit_code == 1
        app.config['PARTICIAPI_SUB_SECRET'] = 'test-secret'
        result = run.invoke(args=['identity-continuity'])
        assert result.exit_code == 1 and json.loads(result.output)['local_collisions'] == 1
        check.assert_not_called()


def test_no_partial_or_exception_text_on_lookup_failure(app, participant):
    app.config['PARTICIAPI_SUB_SECRET'] = 'test-secret'
    participant.xid_key_version = 1
    _membership(participant, 'abc123')
    db.session.commit()
    with patch.object(PolisServerClient, 'check_identity_continuity',
                      side_effect=ValueError('private-token')):
        result = app.test_cli_runner().invoke(args=['identity-continuity'])
        assert result.exit_code == 1
        assert 'No counts returned' in result.output and 'private-token' not in result.output


@pytest.mark.parametrize('rows', [None, [], [('verified', 2)], [('private text', 1)],
                                  [('verified', 1), ('verified', 1)], [('verified', 0)]])
def test_unexpected_identity_totals_stop_the_check(rows):
    client = PolisServerClient('', '', '', 'configured')
    with patch.object(client, '_pg_query', return_value=rows) as query:
        assert client.check_identity_continuity([('abc123', 'before', 'after')]) is None
        assert query.call_args.kwargs['log_error_text'] is False
