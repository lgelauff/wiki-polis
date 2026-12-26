"""The local comparison tool reveals counts only, even when input is malformed."""

import io
import json
import sys

import pytest

from tools.compare_title_rules import main


def _run(monkeypatch, records):
    monkeypatch.setattr(sys, 'argv', ['compare_title_rules'])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(records))
    return main()


def test_comparison_only_counts_english_submissions_and_available_log_entries(monkeypatch, capsys):
    rows = [
        {'language': 'en', 'text': 'Dog personalities', 'logged_title': True},
        {'language': 'en-GB', 'text': 'Dogs bark', 'logged_title': True},
        {'language': 'EN_US', 'text': 'The future of public transport', 'logged_title': False},
        {'language': 'en', 'text': 'Is this a question?'},
        {'language': 'nl', 'text': 'De toekomst van huisdieren', 'logged_title': False},
    ]
    assert _run(monkeypatch, '\n'.join(map(json.dumps, rows))) == 0
    out, err = capsys.readouterr()
    assert err == ''
    assert json.loads(out) == {
        'before': {'both': 1, 'previous_only': 1, 'current_only': 1, 'neither': 1},
        'logged': {'both': 1, 'previous_only': 1, 'current_only': 1, 'neither': 0},
    }


@pytest.mark.parametrize('bad', [
    'Private statement',
    '{"language":"en","text":"Private statement","participant_id":1234}',
    '{"language":"en","text":"Private statement","logged_title":"false"}',
])
def test_invalid_input_never_echoes_a_record_or_prints_partial_counts(monkeypatch, capsys, bad):
    assert _run(monkeypatch, '{"language":"en","text":"Dogs bark"}\n' + bad) == 1
    out, err = capsys.readouterr()
    assert out == ''
    assert err == 'Invalid input. No comparison produced.\n'


def test_paused_comparison_counts_only_supported_rules_and_echoes_no_input(monkeypatch, capsys):
    rows = [
        {'language': 'en-US', 'text': 'Private study rooms need more desks.', 'would_notice': ['specific']},
        {'language': 'en', 'text': 'Library policy must change; fees must fall.', 'would_notice': []},
        {'language': 'fr', 'text': 'Mon avis : ouvrir les portes.', 'would_notice': ['label']},
        {'language': 'de', 'text': 'Mein Vorschlag: bessere Wege', 'would_notice': ['label']},
    ]
    monkeypatch.setattr(sys, 'argv', ['compare_title_rules', '--paused'])
    monkeypatch.setattr(sys, 'stdin', io.StringIO('\n'.join(map(json.dumps, rows))))
    assert main() == 0
    out, err = capsys.readouterr()
    assert not err and all(row['text'] not in out for row in rows)
    checks = json.loads(out)
    assert checks['label'] == {'both': 1, 'previous_only': 0, 'current_only': 0, 'neither': 2}
    assert checks['specific'] == {'both': 0, 'previous_only': 1, 'current_only': 0, 'neither': 1}
    assert checks['one-claim'] == {'both': 0, 'previous_only': 0, 'current_only': 1, 'neither': 1}
    assert checks['title']['neither'] == checks['neutral']['neither'] == 2


@pytest.mark.parametrize('bad', [
    {}, {'would_notice': 'title'}, {'would_notice': ['title', 'title']},
    {'would_notice': ['question']}, {'would_notice': [{}]},
    {'would_notice': [], 'statement_id': 3}, {'would_notice': [], 'logged_title': True},
])
def test_paused_comparison_requires_a_complete_deidentified_log_entry(monkeypatch, capsys, bad):
    monkeypatch.setattr(sys, 'argv', ['compare_title_rules', '--paused'])
    row = {'language': 'en', 'text': 'Private statement'}
    records = [dict(row, would_notice=[]), dict(row, **bad)]
    monkeypatch.setattr(sys, 'stdin', io.StringIO('\n'.join(map(json.dumps, records))))
    assert main() == 1
    out, err = capsys.readouterr()
    assert out == '' and err == 'Invalid input. No comparison produced.\n'


def test_before_rule_keeps_the_historical_question_mark_behavior(monkeypatch, capsys):
    assert _run(monkeypatch, json.dumps({'language': 'en', 'text': '“Library Hours?”'})) == 0
    assert json.loads(capsys.readouterr().out)['before']['previous_only'] == 1
