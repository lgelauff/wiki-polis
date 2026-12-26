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
