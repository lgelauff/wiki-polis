"""The figures in pub_privacy.md come from the code (#569).

Not a wording test: it checks only that each number the participant-facing text states is
still the number the code enforces, so changing a constant without the text fails here.
"""
import re
from pathlib import Path

from services.identity_reveal import REVEAL_COOLDOWN_DAYS, REVEAL_WINDOW_DAYS
from services.reporting_rules import MIN_TOTAL
from services.reminder_batch import RETENTION_AFTER_LAST_MESSAGE

TEXT = (Path(__file__).resolve().parent.parent / 'pub_privacy.md').read_text(encoding='utf-8')


def _numbers() -> set[int]:
    return {int(n) for n in re.findall(r'\b\d+\b', TEXT)}


def test_reveal_waiting_and_window_days_match_the_code():
    assert REVEAL_COOLDOWN_DAYS in _numbers()
    assert REVEAL_WINDOW_DAYS in _numbers()


def test_results_floor_matches_the_code():
    assert MIN_TOTAL in _numbers()


def test_session_lifetime_matches_the_config(app):
    assert app.config['PERMANENT_SESSION_LIFETIME'].days in _numbers()


def test_reminder_record_retention_is_two_weeks_in_the_code():
    # The text says "two weeks"; the constant is 14 days.
    assert RETENTION_AFTER_LAST_MESSAGE.days == 14
    assert 'two weeks' in TEXT
