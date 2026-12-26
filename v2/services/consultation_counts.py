"""Private consultation size snapshots (#500). See ref_data-model.md for counting rules."""
from datetime import datetime, timedelta, timezone
from time import monotonic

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


REFRESH_INTERVAL = timedelta(minutes=15)
# The scheduler runs every five minutes. Allow one tick for a due snapshot.
MAX_AGE = REFRESH_INTERVAL + timedelta(minutes=5)
MAX_BATCH = 50
BATCH_SECONDS = 20


def _now():
    # The SQLAlchemy DateTime columns on both supported databases store naive UTC.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def snapshots_by_id(ids):
    """Suppress unavailable, in-progress and expired results, even if the job is down."""
    if not current_app.config.get('POLIS_DATABASE_URL'):
        return {}
    return {row.conversation_id: row for row in ConsultationCounts.query.filter(
        ConsultationCounts.conversation_id.in_(ids),
        ConsultationCounts.participants.isnot(None),
        ConsultationCounts.statements.isnot(None),
        ConsultationCounts.responses.isnot(None),
        ConsultationCounts.taken_at > _now() - MAX_AGE,
    )}


def invalidate(conversation_id):
    """Queue an immediate refresh in the scheduled transition's transaction."""
    ConsultationCounts.query.filter_by(conversation_id=conversation_id).update({
        ConsultationCounts.generation: ConsultationCounts.generation + 1,
        ConsultationCounts.taken_at: None,
        ConsultationCounts.participants: None, ConsultationCounts.statements: None,
        ConsultationCounts.responses: None,
    }, synchronize_session=False)


def _claim(conversation_id, due_before):
    """Reserve one attempt, rechecking after any concurrent scheduler's commit.

    Lock the parent briefly so two runs can safely create the first snapshot. Never
    keep the write lock during a Polis read. A manual phase change can supersede an
    unfinished read, even in the same second on MariaDB.
    """
    exists = db.session.query(Conversation.id).filter_by(
        id=conversation_id).with_for_update().first()
    if not exists:
        db.session.rollback()
        return None
    row = ConsultationCounts.query.filter_by(
        conversation_id=conversation_id).with_for_update().populate_existing().first()
    if row is None:
        row = ConsultationCounts(conversation_id=conversation_id, generation=0)
        db.session.add(row)
    elif due_before is not None and row.taken_at and row.taken_at > due_before:
        db.session.rollback()
        return None
    row.taken_at = _now()
    row.participants = row.statements = row.responses = None
    row.generation += 1
    generation = row.generation
    db.session.commit()
    return generation


def refresh_counts(conversation_id, *, polis, subject, due_before=None):
    """Return True on success, False on failure, None when another run handled it."""
    if not current_app.config.get('POLIS_DATABASE_URL'):
        return None
    try:
        generation = _claim(conversation_id, due_before)
        if generation is None:
            return None
        conv = db.session.get(Conversation, conversation_id)
        if conv is None:
            db.session.rollback()
            return None
        counts = consultation_counts(conv, polis=polis, subject=subject)
        if counts is None:
            db.session.rollback()  # Claim already committed. Nothing stale to expose.
            return False
        # A newer phase change takes precedence over this result.
        applied = ConsultationCounts.query.filter_by(
            conversation_id=conversation_id, generation=generation).update(
                counts, synchronize_session=False)
        db.session.commit()
        return True if applied else None
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Count refresh failed for consultation %s', conversation_id)
        return False


def refresh_due_counts(*, polis, subject):
    """Refresh a bounded batch after all due phase changes have finished."""
    if not current_app.config.get('POLIS_DATABASE_URL'):
        return
    deadline = monotonic() + BATCH_SECONDS
    cutoff = _now() - REFRESH_INTERVAL
    due = (db.session.query(Conversation.id).outerjoin(ConsultationCounts)
           .filter(db.or_(ConsultationCounts.taken_at.is_(None), ConsultationCounts.taken_at <= cutoff))
           .order_by(ConsultationCounts.taken_at, Conversation.id).limit(MAX_BATCH).all())
    db.session.rollback()
    failures = 0
    for cid, in due:
        if monotonic() >= deadline:
            break
        result = refresh_counts(cid, polis=polis, subject=subject, due_before=cutoff)
        if result is False:
            failures += 1
            if failures == 2:
                break  # Avoid a timeout per consultation during a Polis outage.
        elif result:
            failures = 0
