"""Privacy-safe participant read model for the argument-mapping phase."""

from sqlalchemy.orm import joinedload

from db import (ARGUMENT_SIDES, Argument, ArgumentSideState, ArgumentVote, Conversation,
                FeaturedStatement, Participation)
from services.featured_visibility import visible_featured


def _prioritization_complete(*, both_contributions_done: bool, argument_count: int,
                             selected_count: int, budget: int) -> bool:
    """One side's prioritising is done, or there is none to do: it opens only once both
    sides have a contribution or skip and the side has more arguments than the budget."""
    available = both_contributions_done and argument_count > budget
    return not available or selected_count == budget


def _side_projection(item: dict, side: str, pseudonym: str,
                     both_contributions_done: bool,
                     can_moderate: bool) -> dict:
    arguments = item[f'{side}_args']
    proposed = item[f'{side}_proposed']
    state = item[f'{side}_state']
    selected_ids = item['voted_ids']
    budget = item['k']
    selected_count = sum(argument.id in selected_ids for argument in arguments)
    prioritization_available = both_contributions_done and len(arguments) > budget
    contribution_status = (
        'submitted' if proposed else 'skipped' if state.skipped else 'pending'
    )
    return {
        'contribution': {
            'status': contribution_status,
            'argumentId': proposed.id if proposed else None,
            'capabilities': {
                'submit': proposed is None,
                'skip': contribution_status == 'pending',
            },
        },
        'prioritization': {
            'available': prioritization_available,
            'requiredArgumentCount': budget + 1,
            'argumentCount': len(arguments),
            'selectionBudget': budget,
            'selectedCount': selected_count,
            'complete': _prioritization_complete(
                both_contributions_done=both_contributions_done,
                argument_count=len(arguments), selected_count=selected_count,
                budget=budget,
            ),
        },
        'arguments': [
            {
                'id': argument.id,
                'body': argument.body,
                'own': argument.proposer_pseudonym == pseudonym,
                'selected': argument.id in selected_ids,
                'hidden': bool(argument.hidden),
                'importanceVoteCount': len(argument.votes),
                'capabilities': {
                    'prioritize': prioritization_available and not argument.hidden,
                    'flag': (not argument.hidden
                             and argument.proposer_pseudonym != pseudonym),
                    'moderate': can_moderate,
                },
            }
            for argument in arguments
        ],
    }


def build_argument_mapping_state(
    *, conversation: Conversation, participation: Participation,
    featured_data: list[dict], links: dict, can_moderate: bool = False,
) -> dict:
    featured_statements = []
    for item in featured_data:
        both_done = item['pro_gate'] and item['con_gate']
        pro = _side_projection(
            item, 'pro', participation.pseudonym, both_done, can_moderate,
        )
        con = _side_projection(
            item, 'con', participation.pseudonym, both_done, can_moderate,
        )
        complete = (
            both_done
            and pro['prioritization']['complete']
            and con['prioritization']['complete']
        )
        featured_statements.append({
            'id': item['fs'].id,
            'statement': {
                'id': item['fs'].polis_statement_id,
                'text': item['text'],
            },
            'contributionsComplete': both_done,
            'complete': complete,
            'sides': {'pro': pro, 'con': con},
            'capabilities': {'flagStatement': True},
        })

    complete_count = sum(item['complete'] for item in featured_statements)
    current = next(
        (item['id'] for item in featured_statements if not item['complete']),
        featured_statements[0]['id'] if featured_statements else None,
    )
    return {
        'conversationId': conversation.id,
        'slug': conversation.slug,
        'title': conversation.title,
        'pseudonym': participation.pseudonym,
        'progress': {
            'completed': complete_count,
            'total': len(featured_statements),
            'allDone': bool(featured_statements) and complete_count == len(featured_statements),
            'currentFeaturedStatementId': current,
        },
        'featuredStatements': featured_statements,
        'capabilities': {
            'contribute': True,
            'prioritize': True,
            'flag': True,
            'moderate': can_moderate,
        },
        'links': links,
    }


def arguments_all_done(conversation: Conversation, participation: Participation, *,
                       hidden_tids) -> bool:
    """Whether the argument tab would tell this participant ``allDone`` (#519, BB-6):
    every confirmed featured statement has a contribution or skip on both sides, and the
    prioritising that this opens is finished. For the home page's "caught up" pile.

    Read-only and without Particiapi, unlike the tab itself: it creates no side state and
    fetches no statement text, neither of which the answer depends on. It counts the
    arguments a participant sees (hidden ones left out), as the tab does for them. A new
    featured statement, or new arguments that open prioritising, make it False again.
    """
    featured = (
        visible_featured(conversation.id, hidden_tids)
        .options(joinedload(FeaturedStatement.arguments))
        .all()
    )
    if not featured:
        return False
    featured_ids = [item.id for item in featured]
    participant_id = participation.participant_id
    done_sides = {
        (state.featured_statement_id, state.side)
        for state in ArgumentSideState.query.filter(
            ArgumentSideState.participant_id == participant_id,
            ArgumentSideState.featured_statement_id.in_(featured_ids),
            ArgumentSideState.skipped.is_(True),
        )
    }
    done_sides |= {
        (argument.featured_statement_id, argument.side)
        for argument in Argument.query.filter(
            Argument.featured_statement_id.in_(featured_ids),
            Argument.proposer_pseudonym == participation.pseudonym,
        )
    }
    selected_ids = {
        vote.argument_id
        for vote in ArgumentVote.query.filter_by(participant_id=participant_id)
    }
    budget = int((conversation.argument_vote_data or {}).get('K', 2))
    for item in featured:
        if not all((item.id, side) in done_sides for side in ARGUMENT_SIDES):
            return False
        for side in ARGUMENT_SIDES:
            visible = [argument for argument in item.arguments
                       if argument.side == side and not argument.hidden]
            if not _prioritization_complete(
                both_contributions_done=True, argument_count=len(visible),
                selected_count=sum(argument.id in selected_ids for argument in visible),
                budget=budget,
            ):
                return False
    return True
