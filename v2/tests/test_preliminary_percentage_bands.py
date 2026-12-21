"""Before the final report every percentage of responses reaches the browser as a band
(owner, 2026-12-11; services.reporting_rules.percent_band). One test per viewer who gets
results before close, and one that the final report keeps whole percentages."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from db import AdminRole, Participation, db
from services import reporting_rules
from services.polis_math import ConsensusPosition, OpinionGroup, OpinionPosition, RoundOpinionMath
from tests.test_results_report_api import PAIRED_CHANGES, _results

PERCENT_KEYS = ('percentage', 'percentages')


def _percentages(value, *, under=False):
    """Every value served under a ``percentage`` or ``percentages`` key, at any depth."""
    if isinstance(value, dict):
        if under and set(value) == {'lower', 'upper'}:
            yield value
            return
        for key, item in value.items():
            yield from _percentages(item, under=under or key in PERCENT_KEYS)
    elif isinstance(value, list):
        for item in value:
            yield from _percentages(item, under=under)
    elif under and value is not None:
        yield value


def _assert_only_bands(data):
    served = list(_percentages(data))
    assert served, 'the payload carries no percentage at all'
    for item in served:
        assert isinstance(item, dict), f'an exact percentage was served: {item!r}'
        assert item['upper'] - item['lower'] == reporting_rules.PERCENT_BAND_WIDTH
        assert 0 <= item['lower'] and item['upper'] <= 100


COUNT_KEYS = {
    'counts', 'agree', 'pass', 'disagree', 'voters', 'count', 'base',
    'n_agree', 'n_pass', 'n_disagree', 'n_voters',
}


def _exact_counts(value, *, under_percent=False):
    """Every exact response count in a payload: a non-null value under a count key, at any
    depth. The agree/pass/disagree keys inside ``percentages`` hold bands, not counts."""
    if isinstance(value, dict):
        for key, item in value.items():
            percent = under_percent or key in PERCENT_KEYS
            if key in COUNT_KEYS and not percent and item is not None:
                yield key, item
            yield from _exact_counts(item, under_percent=percent)
    elif isinstance(value, list):
        for item in value:
            yield from _exact_counts(item, under_percent=under_percent)


def _assert_no_exact_counts(data):
    """A participant's or organizer's response before the final report carries nothing an
    exact share could be worked back from."""
    assert list(_exact_counts(data)) == []


def test_count_walker_finds_counts_but_not_the_bands_named_after_them():
    banded = {'percentages': {'agree': {'lower': 50, 'upper': 60}}, 'counts': None}
    assert list(_exact_counts({'statements': [{'informed': banded}]})) == []
    exact = {'percentages': banded['percentages'], 'counts': {'agree': 5, 'voters': 10}}
    assert [key for key, _ in _exact_counts({'statements': [{'informed': exact}]})] == [
        'counts', 'agree', 'voters',
    ]


def _join(conversation, participant):
    db.session.add(Participation(conversation_id=conversation.id, participant_id=participant.id,
                                 pseudonym='steady-otter'))


def test_percentage_walker_tells_a_band_from_a_whole_percent():
    assert list(_percentages({'a': {'percentage': 53}, 'b': [{'percentages': {'agree': {'lower': 50, 'upper': 60}}}]})) == [
        53, {'lower': 50, 'upper': 60},
    ]
    with pytest.raises(AssertionError):
        _assert_only_bands({'percentage': 53})


def test_a_joined_participant_gets_preliminary_results_in_bands(auth_client, conversation, participant):
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False  # report phase: the informed round has ended
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    _join(conversation, participant)
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'preliminary'
    _assert_only_bands(data)
    _assert_no_exact_counts(data)
    statement = data['statements'][0]
    # Nothing a whole percent could be worked back from: no counts, no shift.
    assert statement['informed']['counts'] is None
    assert statement['initial'] is None
    assert statement['agreementShift'] is None


def test_a_joined_organizer_gets_preliminary_results_in_bands_without_counts(
    auth_client, conversation, participant,
):
    """An organizer has the full view after close; before it, the same bands as everyone."""
    conversation.phase_public_results = True
    conversation.phase_informed_voting = False
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    _join(conversation, participant)
    db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                             role='organizer'))
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'preliminary'
    _assert_only_bands(data)
    _assert_no_exact_counts(data)
    assert data['statements'][0]['agreementShift'] is None


def test_a_joined_participant_gets_intermediate_results_in_bands(auth_client, conversation, participant):
    _join(conversation, participant)
    conversation.phase_public_results = True
    db.session.commit()
    group = lambda size: OpinionGroup(
        size, {1: {'n_agree': 11, 'n_voters': 13}}, (OpinionPosition(1, 'agree'),),
    )
    math = RoundOpinionMath(30, (group(16), group(14)), (ConsensusPosition(1, 'agree', 23, 27),))

    with (
        patch('app.PolisServerClient.get_round_opinion_math', return_value=math),
        patch('app.PolisServerClient.get_statements',
              return_value=([], [{'tid': 1, 'txt': 'Visible statement'}], [])),
        patch('app.PolisServerClient.get_polis_stats', return_value={'n_participants': 30}),
    ):
        data = auth_client.get(
            '/api/v1/conversations/test-conv/intermediate-results',
        ).get_json()['data']

    assert data['state'] == 'ready'
    assert len(data['consensus']) == 1 and len(data['groups']) == 2
    _assert_only_bands(data)
    _assert_no_exact_counts(data)
    assert data['consensus'][0]['percentage'] == {'lower': 80, 'upper': 90}      # 23 of 27
    assert set(data['consensus'][0]) == {'choice', 'statement', 'percentage'}   # no counts


def test_a_site_admin_preview_is_in_bands_and_gives_no_shift(admin_client, conversation):
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/report-preview',
        ).get_json()['data']

    assert data['publication'] == 'preview'
    _assert_only_bands(data)
    statement = data['statements'][0]
    assert statement['initial']['percentages']['agree'] == {'lower': 60, 'upper': 70}
    assert statement['informed']['percentages']['pass'] == {'lower': 20, 'upper': 30}
    assert statement['agreementShift'] is None


def test_a_site_admin_preview_carries_only_a_range_of_responses_before_close(
    admin_client, conversation,
):
    """Owner decisions 2026-12-11 and 2026-12-12: before close the preview sends a site
    admin no agree/pass/disagree counts, and the number of responses as a range of five:
    bands beside the exact number would give the exact counts back."""
    conversation.phase_public_results = True
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    db.session.commit()

    with patch('app._build_phase6_results', return_value=_results()):
        data = admin_client.get(
            f'/api/v1/admin/conversations/{conversation.id}/report-preview',
        ).get_json()['data']

    statement = data['statements'][0]
    assert statement['initial']['counts'] == {
        'agree': None, 'pass': None, 'disagree': None, 'voters': {'lower': 20, 'upper': 24},
    }
    assert statement['informed']['counts'] == {
        'agree': None, 'pass': None, 'disagree': None, 'voters': {'lower': 20, 'upper': 24},
    }


@pytest.mark.parametrize('joined', [False, True])
def test_the_final_report_keeps_whole_percentages_and_the_shift(
    auth_client, conversation, participant, joined,
):
    conversation.active = False
    conversation.phase_public_results = True
    conversation.closed_at = datetime.now(timezone.utc)
    conversation.phase6_polis_conversation_id = 'private-phase6-id'
    conversation.report_filter_snapshot = {'excluded_tids': [], 'excluded_pids': []}
    if joined:
        _join(conversation, participant)
    db.session.commit()

    with (
        patch('app._build_phase6_results', return_value=_results()),
        patch('app.PolisServerClient.get_matched_round_participant_count', return_value=18),
        patch('app._report_opinion_groups', return_value=[]),
        patch('app._answer_change_counts', return_value=PAIRED_CHANGES),
    ):
        data = auth_client.get('/api/v1/conversations/test-conv/results').get_json()['data']

    assert data['publication'] == 'final'
    statement = data['statements'][0]
    assert statement['initial']['percentages'] == {'agree': 60, 'pass': 15, 'disagree': 25}
    assert statement['informed']['percentages'] == {'agree': 70, 'pass': 20, 'disagree': 10}
    assert statement['agreementShift'] == 12      # paired, not 70% - 60%
    assert (statement['informed']['counts'] is not None) is joined


def test_final_report_opinion_groups_keep_whole_percentages():
    from services.opinion_results import opinion_groups
    group = OpinionGroup(12, {1: {'n_agree': 11, 'n_voters': 13}}, (OpinionPosition(1, 'agree'),))
    math = RoundOpinionMath(24, (group, group), ())

    final = opinion_groups(math, {1: 'Visible statement'})
    preview = opinion_groups(math, {1: 'Visible statement'}, preview=True)

    assert final[0]['positions'][0]['percentage'] == 85
    assert preview[0]['positions'][0]['percentage'] == {'lower': 80, 'upper': 90}
