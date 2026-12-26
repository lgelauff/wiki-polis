"""Private participation counts (#483). No cross-consultation profile is saved."""

from collections import Counter

from db import Argument, CommandReceipt, FeaturedStatement, Participant, Participation, db
from services.identity import own_consultations


def _arguments(participant_id, ids):
    """Count what this person wrote, never seeds, other participants' work or ratings."""
    return dict(
        db.session.query(FeaturedStatement.conversation_id, db.func.count(Argument.id))
        .join(Argument, Argument.featured_statement_id == FeaturedStatement.id)
        .join(Participation, db.and_(
            Participation.conversation_id == FeaturedStatement.conversation_id,
            Participation.pseudonym == Argument.proposer_pseudonym,
        ))
        .filter(Participation.participant_id == participant_id,
                FeaturedStatement.conversation_id.in_(ids))
        .group_by(FeaturedStatement.conversation_id)
        .all()
    )


def _rewordings(participant_id, ids):
    """New statements use the participation's quota ledger. Rewordings bypass that
    quota, so count their completed submissions separately. Never read draft text."""
    return dict(
        db.session.query(CommandReceipt.conversation_id, db.func.count(db.distinct(
            CommandReceipt.response['statementId'].as_integer())))
        .filter(CommandReceipt.participant_id == participant_id,
                CommandReceipt.conversation_id.in_(ids),
                CommandReceipt.command == 'statement.create',
                CommandReceipt.state == 'completed',
                CommandReceipt.response['kind'].as_string() == 'derivative')
        .group_by(CommandReceipt.conversation_id)
        .all()
    )


def _reactions(participant, conversations, polis, subject):
    """Combine the two rounds only when both configured counts are known."""
    rounds = {
        conv.id: [conv.polis_id] + ([conv.phase6_polis_conversation_id]
                                  if conv.phase6_polis_conversation_id else [])
        for conv in conversations
    }
    # Never use a subject from another consultation if a round was misconfigured.
    occurrences = Counter(z for keys in rounds.values() for z in keys)
    subjects = {}
    for conv in conversations:
        name = subject(participant, conv)
        if name:
            subjects.update({z: name for z in rounds[conv.id] if occurrences[z] == 1})
    counts = polis.get_own_reaction_counts(subjects) if subjects else {}
    return {cid: sum(counts[z] for z in keys) if all(z in counts for z in keys) else None
            for cid, keys in rounds.items()}


def own_contributions(participant: Participant, *, polis, subject, phases, link) -> dict:
    """Return only the caller's real consultations, public navigation and counts."""
    joined = own_consultations(participant)
    if not joined:
        return {'consultations': []}
    conversations = [conv for _, conv in joined]
    ids = [conv.id for conv in conversations]
    arguments = _arguments(participant.id, ids)
    rewordings = _rewordings(participant.id, ids)
    reactions = _reactions(participant, conversations, polis, subject)
    return {'consultations': [{
        'title': conv.title,
        'href': link(conv.slug),
        'phases': sorted(phases(conv)),
        'paused': bool(conv.paused),
        'counts': {
            'reactions': reactions[conv.id],
            'statements': len(part.new_stmt_ids or []) + rewordings.get(conv.id, 0),
            'arguments': arguments.get(conv.id, 0),
        },
    } for part, conv in joined]}
