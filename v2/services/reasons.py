"""The Arguments beta (#400): one open list of reasons per side.

Nobody has to write first, people tick any number of reasons, and the order is the only
thing that shows how often a reason was ticked. This module builds what participants get
while the step runs, so it never puts a count, a date or an author in a payload, and does
not say that the organizers added a reason.
"""

import random

from sqlalchemy.exc import IntegrityError

from db import (ARGUMENT_SIDES, Argument, ArgumentSideState, ArgumentVote, Conversation,
                FeaturedStatement, Participation, db)
from services.argument_commands import HiddenArgument, InvalidArgument
from services.featured_visibility import visible_featured
from services.text_rules import clean_text, fits


def _finished_ids(participation: Participation, featured_ids) -> set[int]:
    """The statements this person is done with: they ticked a reason, added one, or said
    they are done (stored as the side-state ``skipped``, as "Nothing to add" is today)."""
    participant_id = participation.participant_id
    ticked = (db.session.query(Argument.featured_statement_id)
              .join(ArgumentVote, ArgumentVote.argument_id == Argument.id)
              .filter(ArgumentVote.participant_id == participant_id))
    added = (db.session.query(Argument.featured_statement_id)
             .filter(Argument.proposer_pseudonym == participation.pseudonym))
    said = (db.session.query(ArgumentSideState.featured_statement_id)
            .filter(ArgumentSideState.participant_id == participant_id,
                    ArgumentSideState.skipped.is_(True)))
    return {row[0] for row in ticked.union(added, said)} & set(featured_ids)


def reason_tasks(conversation: Conversation, participation: Participation, *,
                 hidden_tids) -> dict[str, int] | None:
    """The participant's open statements, by the tab's own rule. None without statements."""
    featured_ids = [item.id for item in visible_featured(conversation.id, hidden_tids)]
    if not featured_ids:
        return None
    return {'reasons': len(featured_ids) - len(_finished_ids(participation, featured_ids))}


def build_reason_state(*, conversation: Conversation, participation: Participation,
                       featured: list[FeaturedStatement], texts: dict[int, str],
                       links: dict, can_moderate: bool) -> dict:
    """What the Arguments tab shows. Moderators also get hidden reasons, last in the list."""
    featured = list(featured)
    random.Random(participation.participant_id).shuffle(featured)
    featured_ids = [item.id for item in featured]
    ticks = dict(
        db.session.query(ArgumentVote.argument_id, db.func.count(ArgumentVote.id))
        .join(Argument, ArgumentVote.argument_id == Argument.id)
        .filter(Argument.featured_statement_id.in_(featured_ids))
        .group_by(ArgumentVote.argument_id).all()
    )
    own_ticks = {
        row[0] for row in db.session.query(ArgumentVote.argument_id)
        .filter(ArgumentVote.participant_id == participation.participant_id)
    }
    finished = _finished_ids(participation, featured_ids)
    reasons: dict[tuple[int, str], list[Argument]] = {}
    for argument in Argument.query.filter(Argument.featured_statement_id.in_(featured_ids)):
        reasons.setdefault((argument.featured_statement_id, argument.side), []).append(argument)

    def side(featured_id: int, name: str) -> dict:
        items = reasons.get((featured_id, name), [])
        # Most ticks first; the newest first when tied (ids follow the order of adding).
        ranked = sorted((item for item in items if can_moderate or not item.hidden),
                        key=lambda item: (item.hidden, -ticks.get(item.id, 0), -item.id))
        return {
            'canAdd': all(item.proposer_pseudonym != participation.pseudonym for item in items),
            'reasons': [{
                'id': item.id,
                'body': item.body,
                'own': item.proposer_pseudonym == participation.pseudonym,
                'selected': item.id in own_ticks,
                'hidden': bool(item.hidden),
                'capabilities': {
                    'tick': not item.hidden,
                    'flag': not item.hidden and item.proposer_pseudonym != participation.pseudonym,
                    'moderate': can_moderate,
                },
            } for item in ranked],
        }

    cards = [{
        'id': item.id,
        'statement': {'id': item.polis_statement_id, 'text': texts[item.id]},
        'complete': item.id in finished,
        'sides': {name: side(item.id, name) for name in ARGUMENT_SIDES},
    } for item in featured]
    return {
        'conversationId': conversation.id,
        'slug': conversation.slug,
        'title': conversation.title,
        'pseudonym': participation.pseudonym,
        'progress': {
            'completed': len(finished),
            'total': len(cards),
            'allDone': bool(cards) and len(finished) == len(cards),
            'currentFeaturedStatementId': next(
                (card['id'] for card in cards if not card['complete']),
                cards[0]['id'] if cards else None,
            ),
        },
        'featuredStatements': cards,
        'links': links,
    }


def set_reason_tick(*, conversation: Conversation, participation: Participation, hidden_tids,
                    argument_id: int, selected: bool, touch) -> bool:
    """Tick or untick one reason, own reasons included, as the current version allows.
    Returns whether the participant is done with the statement afterwards."""
    argument = Argument.query.filter(
        Argument.id == argument_id, Argument.featured_statement_id.in_(
            visible_featured(conversation.id, hidden_tids).with_entities(FeaturedStatement.id)),
    ).first_or_404()
    if selected and argument.hidden:
        raise HiddenArgument()
    featured_id = argument.featured_statement_id
    # Serializes the same tick sent from two tabs.
    Participation.query.filter_by(id=participation.id).with_for_update().one()
    existing = ArgumentVote.query.filter_by(
        participant_id=participation.participant_id, argument_id=argument_id).first()
    if selected and existing is None:
        db.session.add(ArgumentVote(
            participant_id=participation.participant_id, argument_id=argument_id))
        touch(participation)
    elif not selected and existing is not None:
        db.session.delete(existing)
        touch(participation)
    db.session.commit()
    return featured_id in _finished_ids(participation, [featured_id])


def finish_statement(*, conversation: Conversation, participation: Participation, hidden_tids,
                     featured_statement_id: int, touch) -> None:
    """The participant is done with this statement, with or without ticks. They can still
    tick and add afterwards."""
    visible_featured(conversation.id, hidden_tids).filter_by(
        id=featured_statement_id).first_or_404()

    def store():
        Participation.query.filter_by(id=participation.id).with_for_update().one()
        states = {state.side: state for state in ArgumentSideState.query.filter_by(
            participant_id=participation.participant_id,
            featured_statement_id=featured_statement_id)}
        for side in ARGUMENT_SIDES:
            if side in states:
                states[side].skipped = True
            else:
                db.session.add(ArgumentSideState(
                    participant_id=participation.participant_id,
                    featured_statement_id=featured_statement_id, side=side, skipped=True))
        touch(participation)
        db.session.commit()

    try:
        store()
    except IntegrityError:
        # Adding a reason at the same moment created one of the two rows.
        db.session.rollback()
        store()


def add_organizer_reason(*, conversation: Conversation, featured_statement_id: int,
                         side: str, body: str, audit) -> tuple[Argument, bool]:
    """Add a reason without an author: a NULL ``proposer_pseudonym`` marks it as the
    organizers'. The same text on the same side again returns the reason that is there."""
    FeaturedStatement.query.filter_by(
        id=featured_statement_id, conversation_id=conversation.id, confirmed_by_admin=True,
    ).first_or_404()
    text = clean_text(body)
    if side not in ARGUMENT_SIDES or not fits(text):
        raise InvalidArgument()
    wanted = {'featured_statement_id': featured_statement_id, 'side': side,
              'proposer_pseudonym': None}
    for existing in Argument.query.filter_by(**wanted):
        if existing.body == text:
            db.session.commit()
            return existing, False
    argument = Argument(**wanted, body=text)
    db.session.add(argument)
    db.session.commit()
    audit(argument.id, featured_statement_id)
    return argument, True
