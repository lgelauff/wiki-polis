"""The list of consultations whose Polis conversation shows waiting statements, and its --fix."""
from unittest.mock import patch

import pytest

from db import AuditEvent, db
from polis_admin import PolisServerClient

WAITING = ([{'tid': 3, 'txt': 'A private draft'}], [], [])


@pytest.fixture
def run(app, conversation):
    conversation.statement_moderation_policy = 'auto_approve'
    db.session.commit()

    def invoke(*args, strict=False, buckets=WAITING):
        with (patch('app._load_statement_buckets', return_value=buckets),
              patch('app.PolisServerClient.get_strict_moderation', return_value=strict),
              patch('app.PolisServerClient.moderate') as moderate,
              patch('app.PolisServerClient.set_strict_moderation') as set_strict):
            result = app.test_cli_runner().invoke(args=['waiting-visible', *args])
        moderate.assert_not_called()
        return result, set_strict
    return invoke


def test_lists_without_changing_anything(run, conversation):
    result, set_strict = run()

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [f'{conversation.slug}\tauto_approve\t1']
    assert 'private draft' not in result.output
    set_strict.assert_not_called()


def test_leaves_out_what_is_right_already_and_says_what_was_not_checked(run, conversation):
    result, _ = run(strict=True)
    assert result.stdout == ''

    result, set_strict = run('--fix', conversation.slug, strict=None)
    assert result.stdout == '' and 'not checked' in result.stderr
    set_strict.assert_not_called()


def test_fix_only_makes_polis_hide_waiting_statements(run, conversation):
    result, set_strict = run('--fix', conversation.slug)

    assert result.exit_code == 0, result.output
    set_strict.assert_called_once_with(conversation.polis_id, True)
    db.session.refresh(conversation)
    assert conversation.statement_moderation_policy == 'auto_approve'
    assert AuditEvent.query.filter_by(operation='statement.moderation_policy.set').count() == 1


def test_fix_refuses_an_unknown_slug(run):
    result, set_strict = run('--fix', 'no-such-slug')
    assert result.exit_code != 0
    set_strict.assert_not_called()


@pytest.mark.parametrize('rows, expected', [
    ([(True,)], True), ([(False,)], False), ([], None), (None, None),
])
def test_the_setting_is_read_from_the_polis_database(rows, expected):
    client = PolisServerClient('http://polis', 'a@b.invalid', 'x', db_url='postgresql://test')
    with patch.object(client, '_pg_query', return_value=rows) as query:
        assert client.get_strict_moderation('abc123') is expected
        assert query.call_args.args[1] == ('abc123',)
        assert client.get_strict_moderation('no; good') is None
    assert query.call_count == 1
