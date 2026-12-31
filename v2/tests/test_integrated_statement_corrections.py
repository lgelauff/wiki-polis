"""Regression cases for #757 with the bounded similarity lookup (#694)."""
from unittest.mock import patch

from db import StatementRevision, db
from services import similar_statements
from tests.test_explore_api import _join
from tests.test_statement_checks import _buckets, _check, _stats_db


def test_only_latest_wording_for_eligible_recent_ids_affects_the_draft_hint(
    app, auth_client, participant, conversation, monkeypatch,
):
    _join(participant, conversation)
    app.config['STATEMENT_DUPLICATE_MIN_SIMILARITY'] = 1.0
    monkeypatch.setattr(similar_statements, 'MAX_CANDIDATES', 2)
    rows = _buckets(
        pending=[(3, 'A recent pending item.')],
        approved=[(1, 'Old candidate.'), (2, 'Original statement.')],
        hidden=[(4, 'Now hidden.')],
    )
    for tid, text in [(1, 'Outside the cap.'), (2, 'Intermediate.'), (2, 'Latest wording.'),
                      (4, 'Hidden correction.')]:
        db.session.add(StatementRevision(conversation_id=conversation.id, polis_statement_id=tid,
                                         old_text='Old.', new_text=text))
    db.session.commit()
    server = _stats_db(rows)
    with patch('app._polis_server_client', return_value=server):
        for draft in ['Outside the cap.', 'Intermediate.', 'Hidden correction.', 'Original statement.']:
            assert not _check(auth_client, 'similar', {'text': draft}).get_json()['data']['noticed']
        answer = _check(auth_client, 'similar', {'text': 'Latest wording.'})
        assert answer.get_json()['data']['existing'] == {'text': 'Latest wording.'}
    for call in server._pg_query.call_args_list:
        assert call.args[1] == (conversation.polis_id, False, [], 2)
        assert call.kwargs == {'timeout_ms': 500, 'log_error_text': False}
