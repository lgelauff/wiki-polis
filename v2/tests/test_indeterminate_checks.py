import json
import logging

from logging_setup import RedactingJsonFormatter
from services.eligibility import _log_indeterminate
from tools.indeterminate_checks import summarize


def test_operator_counts_live_checks_without_returning_account_ids(app, caplog):
    with caplog.at_level(logging.WARNING):
        for kept in (None, 'eligible'):
            _log_indeterminate('p-1', 924567, [{'metric': 'age'}, {'metric': 'age'},
                                               {'metric': 'edits'}], conversation_id=7, kept=kept)
        _log_indeterminate('p-1', 924567, [], conversation_id=8)
    formatter = RedactingJsonFormatter()
    output = summarize(formatter.format(record) for record in caplog.records)
    assert output == {'unparsed': 0, 'groups': [
        {'policy': 'p-1', 'conversation_id': 7, 'checks': 2, 'kept_eligible': 1,
         'metrics': {'age': 2, 'edits': 2}},
        {'policy': 'p-1', 'conversation_id': 8, 'checks': 1, 'kept_eligible': 0,
         'metrics': {'unknown': 1}},
    ]}
    assert '924567' not in json.dumps(output)


def test_old_logs_have_no_process_and_unrelated_or_malformed_input_stays_private():
    message = 'eligibility check indeterminate policy=p-2 participant_id=123 metrics=age'

    def event(text):
        return json.dumps({'service': 'wiki-polis', 'message': text, 'stack': 'Private'})

    output = summarize(['bad JSON Private', event('unrelated'), event(message),
                        event(message + ' Private'), event(42)])
    assert output == {'unparsed': 2, 'groups': [
        {'policy': 'p-2', 'conversation_id': None, 'checks': 1, 'kept_eligible': 0,
         'metrics': {'age': 1}},
    ]}
