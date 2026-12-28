"""Exercise the offline positive question without a service or participant data."""

import io
import sys

import pytest

from tools import statement_form_trial as trial


def test_direct_examples_never_get_a_model_question():
    assert trial.plan('en1') == {'rule': 'question'}
    for key in ('en2', 'nl1', 'nl2', 'fr1', 'fr2'):
        assert trial.plan(key) == {'rule': 'framing'}


def test_doubtful_signs_and_experiences_are_context_only():
    for key in ('en3', 'en4', 'en5', 'nl3', 'nl4', 'nl5', 'fr3', 'fr4'):
        step = trial.plan(key)
        assert 'rule' not in step
        assert step['question'].startswith('Is this a statement')
        assert 'yes, no or unsure' in step['question']
    assert 'no familiar verb' in trial.plan('en3')['question']
    assert 'may open with a verb' in trial.plan('nl3')['question']


def test_only_no_counts_as_a_possible_model_tip():
    assert trial.summarize({'en3': 'Yes', 'en4': 'unsure', 'fr3': ' NO ', 'nl3': 'no, maybe'}) == {
        'direct': 6, 'yes': 1, 'no': 1, 'unsure': 1, 'unusable': 5,
    }


@pytest.mark.parametrize('bad', ['{"unknown":"private"}', '{"nl1":"yes"}', 'not json'])
def test_only_answers_to_planned_examples_are_accepted(monkeypatch, capsys, bad):
    monkeypatch.setattr(sys, 'argv', ['trial', '--answers'])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(bad))
    assert trial.main() == 1
    assert capsys.readouterr() == ('', 'Invalid trial input.\n')
