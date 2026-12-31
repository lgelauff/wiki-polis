"""Shared visibility rules for statements and their arguments."""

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


def verified_approved(rows):
    """Withhold disputed ids even if one of the source rows says approved."""
    pending, approved, hidden = rows
    withheld = {str(row.get('tid')) for bucket in (pending, hidden) for row in bucket}
    return [row for row in approved
            if not row.get('unverified') and str(row.get('tid')) not in withheld]
