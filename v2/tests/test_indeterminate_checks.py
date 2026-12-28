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
    assert output == {'live': [], 'unparsed': 0, 'groups': [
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
    assert output == {'live': [], 'unparsed': 2, 'groups': [
        {'policy': 'p-2', 'conversation_id': None, 'checks': 1, 'kept_eligible': 0,
         'metrics': {'age': 1}},
    ]}


def test_failed_calls_have_no_rate_and_older_warnings_cannot_inflate_it():
    def event(message):
        return json.dumps({'service': 'wiki-polis', 'logger': 'wiki-polis.eligibility.calls',
                           'message': message})

    output = summarize([
        event('eligibility live policy=p outcome=failed kept=0 metrics=-'),
        event('eligibility check indeterminate policy=p participant_id=123 metrics=age'),
        event('eligibility live policy=q outcome=conclusive kept=0 metrics=-'),
        event('eligibility live policy=unsafe text Private'),
    ])
    assert output['unparsed'] == 1
    assert 'Private' not in json.dumps(output)
    failed, answered = output['live']
    assert failed['failed'] == 1 and failed['answered'] == 0
    assert failed['indeterminate_rate'] is None
    assert answered['answered'] == 1 and answered['indeterminate_rate'] == 0
    assert output['groups'][0]['checks'] == 1
