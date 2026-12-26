"""One scope for participant-facing featured statements and commands (#786)."""

from collections.abc import Set

from db import FeaturedStatement


def visible_featured(conversation_id: int, hidden_tids: Set[int]):
    """Use Explore ids even for the informed vote. Hiding is reversible: the
    selection, its arguments and its association with the second round stay intact.
    """
    query = FeaturedStatement.query.filter_by(
        conversation_id=conversation_id, confirmed_by_admin=True,
    )
    if hidden_tids:
        query = query.filter(FeaturedStatement.polis_statement_id.notin_(hidden_tids))
    return query
