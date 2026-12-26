"""Private consultation size snapshots (#500). See ref_data-model.md for counting rules."""
from datetime import datetime, timedelta, timezone

from flask import current_app

from db import (Argument, ArgumentVote, ConsultationCounts, Conversation, FeaturedStatement,
                Participant, Participation, db)


def _argument_responses(conversation_id):
    """One response per person and featured statement, across both sides and all actions."""
    proposals = (db.session.query(FeaturedStatement.id, Participation.participant_id)
                 .join(Argument, Argument.featured_statement_id == FeaturedStatement.id)
                 .join(Participation, Participation.pseudonym == Argument.proposer_pseudonym)
                 .filter(FeaturedStatement.conversation_id == conversation_id,
                         Participation.conversation_id == conversation_id))
    ratings = (db.session.query(FeaturedStatement.id, ArgumentVote.participant_id)
               .join(Argument, Argument.featured_statement_id == FeaturedStatement.id)
               .join(ArgumentVote, ArgumentVote.argument_id == Argument.id)
               .filter(FeaturedStatement.conversation_id == conversation_id))
    return proposals.union(ratings).all()


def consultation_counts(conversation, *, polis, subject):
    """Merge Explore and informed votes with Arguments. Persist only the three totals."""
    upstream = polis.get_consultation_counts(
        conversation.polis_id, conversation.phase6_polis_conversation_id)
    if upstream is None:
        return None
    statements, voters = upstream
    arguments = _argument_responses(conversation.id)
    authors = {person for _, person in arguments}
    participants = len(voters) + len(authors)
    if authors and voters:
        # Without trusted-sub binding, adding the two populations would double count
        # people who did both. Suppress sizes when we cannot reliably match them.
        subjects = {subject(person, conversation)
                    for person in Participant.query.filter(Participant.id.in_(authors))}
        voting = {name for name, _ in voters}
        if None in subjects or None in voting or len(subjects) != len(authors):
            return None
        participants -= len(subjects & voting)
    return {
        'participants': participants, 'statements': statements,
        'responses': sum(count for _, count in voters) + len(arguments),
    }


def refresh_counts(conversation_id, *, polis, subject):
    """Called after the phase transaction commits or in the scheduler. Isolate failures."""
    try:
        conv = db.session.get(Conversation, conversation_id)
        if conv is None:
            return
        counts = consultation_counts(conv, polis=polis, subject=subject)
        if counts is not None:
            db.session.merge(ConsultationCounts(
                conversation_id=conversation_id, taken_at=datetime.now(timezone.utc), **counts))
            db.session.commit()
            return
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Count refresh failed for consultation %s', conversation_id)
    # A previous success must not look current after a failed read.
    try:
        ConsultationCounts.query.filter_by(conversation_id=conversation_id).delete()
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Could not clear counts for consultation %s', conversation_id)


def refresh_due_counts(*, polis, subject):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    due = (db.session.query(Conversation.id).outerjoin(ConsultationCounts)
           .filter(db.or_(ConsultationCounts.taken_at.is_(None), ConsultationCounts.taken_at <= cutoff))
           .order_by(Conversation.id).all())
    for cid, in due:
        refresh_counts(cid, polis=polis, subject=subject)
