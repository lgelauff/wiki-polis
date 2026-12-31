"""Tests for the statement advising module (#56).

The examples are drawn directly from the issue's good/bad cases so the heuristics
stay anchored to the documented intent.
"""
import pytest

from statement_advisor import CheckId, Severity, advise


def _warned(advice, check: CheckId) -> bool:
    return any(f.check is check and f.severity is Severity.WARN for f in advice.flags)


# ── Good statements should pass cleanly ─────────────────────────────────────

def test_good_statement_is_clean():
    advice = advise(
        "The Wikimedia Foundation should publish a detailed annual report on how "
        "discretionary grants are allocated."
    )
    assert advice.ok, advice.to_dict()


def test_good_specific_policy_claim_clean():
    advice = advise("Editors should be required to disclose paid contributions on their user page.")
    assert advice.ok, advice.to_dict()


# ── Atomicity (compound claims) ─────────────────────────────────────────────

def test_compound_two_claims_flagged():
    advice = advise(
        "Wikipedia should require reliable sources and editors should disclose "
        "conflicts of interest."
    )
    assert _warned(advice, CheckId.ATOMICITY)


def test_noun_list_and_is_not_compound():
    # The issue's named false-positive case: syntactic "and", single claim.
    advice = advise("Wikipedia and Wikimedia are both affected by declining editor retention.")
    assert not _warned(advice, CheckId.ATOMICITY), advice.to_dict()


# ── Statement form (questions / titles) ─────────────────────────────────────

def test_question_form_flagged():
    advice = advise("Shouldn't the Wikimedia Foundation be more transparent?")
    assert _warned(advice, CheckId.FORM)


def test_title_fragment_flagged():
    advice = advise("Editor retention")
    assert _warned(advice, CheckId.FORM)


# The example table for the title rule (#712). Real claims must pass, with or without a
# claim word the old list knew; titles must be flagged. The old rule (at most four words
# and none of about twenty claim words) flagged every one of these.
REAL_CLAIMS = [
    "Dogs have friendly personalities.",
    "Cats sleep a lot.",
    "Meetings run too long.",
    "Admins need more support.",
    "Volunteers deserve thanks.",
    "Dogs bark at night!",
    "The library opens late.",
    "Bikes help cities.",
    "Rents keep rising.",
    "We need more admins.",
]
TITLES = [
    "Dog personalities",
    "The future of pets",
    "Policy on remote work",
    "About the budget",
    "Community Health",
    "Remote Work Policy",
    "Thoughts on moderation",
    "Pet ownership",
]


@pytest.mark.parametrize("text", REAL_CLAIMS)
def test_a_short_sentence_with_any_verb_is_not_a_title(text):
    assert not _warned(advise(text), CheckId.FORM)


@pytest.mark.parametrize("text", TITLES)
def test_title_signs_are_flagged(text):
    assert _warned(advise(text), CheckId.FORM)


def test_a_sentence_ending_is_enough_even_in_title_case():
    # "." or "!" makes it a sentence, whatever its capitals or opener.
    assert not _warned(advise("Community Health Matters."), CheckId.FORM)
    assert not _warned(advise("About time we met in person!"), CheckId.FORM)


def test_a_claim_word_outweighs_the_title_signs():
    # An opener or Title Case is a title sign only when no claim word is present.
    assert not _warned(advise("Policies on remote work should change"), CheckId.FORM)
    assert not _warned(advise("The future of work is remote"), CheckId.FORM)
    assert _warned(advise("The future of public transport"), CheckId.FORM)
    assert _warned(advise("Climate Policy Options"), CheckId.FORM)


def test_without_an_ending_a_longer_plain_sentence_still_passes():
    # No title sign: not Title Case, no opener, more than three words.
    assert not _warned(advise("Dogs have friendly personalities"), CheckId.FORM)


# ── Neutrality (loaded language) ────────────────────────────────────────────

def test_loaded_language_flagged():
    advice = advise(
        "Wikipedia's bureaucratic deletion process unjustly silences new editors."
    )
    assert _warned(advice, CheckId.NEUTRALITY)


# ── Concreteness (vague aspirations) ────────────────────────────────────────

def test_vague_aspiration_flagged():
    advice = advise("Wikimedia should have a healthier community.")
    assert _warned(advice, CheckId.CONCRETENESS)


def test_vague_things_should_be_better_flagged():
    advice = advise("Things should be better.")
    assert _warned(advice, CheckId.CONCRETENESS)


# ── Scope (absolutes) ───────────────────────────────────────────────────────

def test_absolute_scope_flagged():
    advice = advise("Every article must always cite at least three independent sources.")
    assert _warned(advice, CheckId.SCOPE)


# ── Shape of the result ─────────────────────────────────────────────────────

def test_empty_statement_warns_form():
    advice = advise("   ")
    assert _warned(advice, CheckId.FORM)


def test_to_dict_is_serialisable():
    d = advise("Editors should disclose paid contributions.").to_dict()
    assert set(d) == {"ok", "flags"}
    assert all(set(f) == {"check", "severity", "message"} for f in d["flags"])


@pytest.mark.parametrize('text', [
    'Dogs bark', 'Walking helps', 'Bikes help cities', 'Rents keep rising',
    'We need housing', 'More bike lanes', 'We sing', 'I teach',
    'School Lunches:', 'About Climate Policy…', 'Community Health！',
])
def test_length_alone_or_a_punctuated_heading_never_triggers_a_title(text):
    assert not _warned(advise(text), CheckId.FORM)


def test_the_paused_rule_against_the_pre_712_example_table():
    import json

    from tools.compare_title_rules import compare

    inputs = (json.dumps({'language': 'en', 'text': text}) for text in REAL_CLAIMS + TITLES)
    assert compare(inputs)['before'] == {
        'both': 8, 'previous_only': 10, 'current_only': 0, 'neither': 0,
    }


@pytest.mark.parametrize('text', [
    'Any AI interface Wikimedia builds should send readers to Wikipedia articles rather than answering in place of them.',
    'Wikimedia should apply the same reuse conditions to every AI developer, rather than negotiating agreements one at a time.',
    'Readers who receive accurate Wikipedia-derived answers from an AI assistant are being served well, even when they never visit Wikipedia.',
    'Any library the city opens must have a study room.',
    'Editors should apply uniform rules to every page.',
    'Editors can benefit even if they never log in.',
])
def test_calibrated_scope_exceptions(text):
    assert not _warned(advise(text), CheckId.SCOPE)


@pytest.mark.parametrize('text', [
    'Developers are taking content without returning any.',
    'Every reader agrees with this rule.',
    'Newcomers never need help.',
    'Any interface we build should always redirect to the source.',
    'Editors should apply the same rules to every page, even though nobody agrees.',
])
def test_other_absolute_claims_still_warn(text):
    assert _warned(advise(text), CheckId.SCOPE)
