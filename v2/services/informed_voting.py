"""Participant informed-voting read model."""

import random
from collections.abc import Callable

from sqlalchemy.orm import joinedload

from services.featured_visibility import visible_featured
from db import Argument, FeaturedStatement, Participation, db
from services.vote_choices import POLIS_CHOICES


def votable_statement_ids(conversation_id: int, *, hidden_tids) -> set[int]:
    """The phase-6 Polis statement ids of the cards a participant can answer: the same
    cards ``build_informed_voting_state`` counts as its progress total. For counting what
    is left for many people at once (#689); a test keeps the two the same."""
    featured = visible_featured(conversation_id, hidden_tids).all()
    return {item.phase6_polis_statement_id for item in featured
            if item.statement_text and item.phase6_polis_statement_id is not None}


def build_informed_voting_state(
    *, conversation_id: int, participation: Participation,
    participant_payload: dict, hidden_tids=frozenset(),
    read_own_votes: Callable[[list[int]], dict[int, int] | None] | None = None,
    newest_first: bool = False, withhold_helpful_votes: bool = False,
) -> dict:
    """Build a stable, privacy-safe queue from local content and upstream progress.

    ``read_own_votes`` takes the phase-6 statement ids this participant has answered
    and returns their own Polis vote per id, or None when it cannot be read. It is asked
    at most once, and only when there is an answered card. Its result goes into the
    returned cards (``choice``) and nowhere else: it is not stored.

    ``newest_first``: among equally supported arguments, as the beta of Arguments ranks them
    (#400); otherwise the oldest first. ``withhold_helpful_votes``: the beta of Arguments still runs beside this round
    (Advanced mode), so the counts stay out until it is over (#400).
    """
    featured = (
        visible_featured(conversation_id, hidden_tids)
        .options(joinedload(FeaturedStatement.arguments).joinedload(Argument.votes))
        .all()
    )
    eligible = [item for item in featured if item.statement_text]
    by_id = {item.id: item for item in eligible}
    stored_order = list(participation.phase6_card_order or [])
    if participation.phase6_card_order is None:
        stored_order = list(by_id)
        random.shuffle(stored_order)
    appended = [item_id for item_id in by_id if item_id not in set(stored_order)]
    effective_order = [item_id for item_id in stored_order if item_id in by_id] + appended
    if participation.phase6_card_order != effective_order:
        participation.phase6_card_order = effective_order
        db.session.commit()

    voted_tids = {
        int(value) for value in participant_payload.get('votes', [])
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit())
    }
    answered_tids = sorted(
        item.phase6_polis_statement_id for item in eligible
        if item.phase6_polis_statement_id is not None
        and item.phase6_polis_statement_id in voted_tids
    )
    own_votes = (
        read_own_votes(answered_tids) if read_own_votes is not None and answered_tids else None
    ) or {}
    cards = []
    for featured_id in effective_order:
        item = by_id[featured_id]
        voted = (
            item.phase6_polis_statement_id is not None
            and item.phase6_polis_statement_id in voted_tids
        )
        visible_arguments = [argument for argument in item.arguments if not argument.hidden]

        def arguments(side: str) -> list[dict]:
            ranked = sorted(
                (argument for argument in visible_arguments if argument.side == side),
                key=lambda argument: (-len(argument.votes),
                                      -argument.id if newest_first else argument.id),
            )[:10]
            return [
                {'id': argument.id, 'body': argument.body,
                 'helpfulVotes': None if withhold_helpful_votes else len(argument.votes)}
                for argument in ranked
            ]

        cards.append({
            'featuredStatementId': item.id,
            'statement': item.statement_text,
            'canVote': item.phase6_polis_statement_id is not None,
            'voted': voted,
            # The participant's own earlier answer, for an answered card only (#327).
            'choice': (
                POLIS_CHOICES.get(own_votes.get(item.phase6_polis_statement_id))
                if voted else None
            ),
            'arguments': {'for': arguments('pro'), 'against': arguments('con')},
        })

    # Progress counts only the cards a participant can answer. A card without a phase-6
    # statement id can never be voted, so counting it would keep the round from ever
    # completing (#319).
    votable = [card for card in cards if card['canVote']]
    completed = sum(card['voted'] for card in votable)
    return {
        'cards': cards,
        'progress': {
            'completed': completed,
            'total': len(votable),
            'remaining': max(0, len(votable) - completed),
            'allDone': bool(votable) and completed == len(votable),
        },
    }
