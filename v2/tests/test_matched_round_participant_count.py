from unittest.mock import patch

import pytest

from polis_admin import PolisServerClient


@pytest.mark.parametrize(
    ('rows', 'expected'),
    [([(12,)], 12), ([(0,)], 0), ([], None), (None, None)],
)
def test_matched_round_count_passes_round_specific_exclusions(rows, expected):
    client = PolisServerClient('', '', '', db_url='postgresql://polis')

    with patch.object(client, '_pg_query', return_value=rows) as query:
        assert client.get_matched_round_participant_count(
            'Explore123', 'Informed12',
            p2_excluded_pids=[4], p6_excluded_pids=[8, 11],
        ) == expected

    query.assert_called_once()
    _, params, _ = query.call_args.args
    assert params == ('Explore123', 'Informed12', [4], [8, 11])


@pytest.mark.parametrize(
    ('db_url', 'explore_id', 'informed_id'),
    [
        ('', 'Explore123', 'Informed12'),
        ('postgresql://polis', '', 'Informed12'),
        ('postgresql://polis', 'Explore123', 'invalid-id'),
        ('postgresql://polis', 'Explore123', 'Explore123'),
    ],
)
def test_matched_round_count_skips_missing_or_invalid_rounds(db_url, explore_id, informed_id):
    client = PolisServerClient('', '', '', db_url=db_url)

    with patch.object(client, '_pg_query') as query:
        assert client.get_matched_round_participant_count(explore_id, informed_id) is None

    query.assert_not_called()


def test_matched_count_is_queried_only_for_full_closed_reports(
    app, conversation, participant,
):
    from datetime import datetime, timezone
    from unittest.mock import patch

    from flask import g

    from db import Participation, db
    from tests.conftest import login

    guest = app.test_client()
    joined = app.test_client()
    login(joined, participant.mw_username)
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'phase6test'
    db.session.commit()

    endpoint = '/api/v1/conversations/test-conv/results'
    with patch('app.PolisServerClient.get_matched_round_participant_count', return_value=0) as count:
        assert joined.get(endpoint).get_json()['data']['participation']['matchedRounds'] is None
        count.assert_not_called()

        conversation.active = False
        conversation.closed_at = datetime.now(timezone.utc)
        conversation.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': [7]}
        db.session.commit()

        g.pop('participant', None)
        assert guest.get(endpoint).get_json()['data']['participation']['matchedRounds'] is None
        count.assert_not_called()

        g.pop('participant', None)
        assert joined.get(endpoint).get_json()['data']['participation']['matchedRounds'] == 0
        count.assert_called_once_with(conversation.polis_id, 'phase6test', p6_excluded_pids=[7])
