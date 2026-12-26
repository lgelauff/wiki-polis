"""Polis vote-table/API signs, shared by both rounds. The export inverts them."""

POLIS_VALUES = {'agree': -1, 'pass': 0, 'disagree': 1}
POLIS_CHOICES = {value: choice for choice, value in POLIS_VALUES.items()}
