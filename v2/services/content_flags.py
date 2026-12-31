"""Participant content-flag command shared by HTML and JSON adapters."""

from dataclasses import dataclass

from db import FLAG_CATEGORIES, FLAG_CONTENT_TYPES, ContentFlag, Conversation, Participation, db
from services.text_rules import clean_note


class InvalidFlag(ValueError):
    pass


@dataclass(frozen=True)
class FlagResult:
    flag: ContentFlag
    created: bool


def valid_flag_category(content_type, category) -> bool:
    # Feedback on a statement's wording is available before or after any vote.
    # It never records or implies a particular choice (#287).
    return (content_type in FLAG_CONTENT_TYPES and category in FLAG_CATEGORIES
            and (category != 'unclear' or content_type == 'statement'))


def submit_content_flag(
    *, conversation: Conversation, participation: Participation,
    content_type: str, target_id: int, category: str, detail: str | None,
    audit,
) -> FlagResult:
    if not valid_flag_category(content_type, category):
        raise InvalidFlag()
    clean_detail = clean_note(detail)
    if category == 'other' and not clean_detail:
        raise InvalidFlag()
    target = {'statement_tid': target_id} if content_type == 'statement' else {
        'argument_id': target_id,
    }
    lookup = {
        'conversation_id': conversation.id,
        'participant_id': participation.participant_id,
        'content_type': content_type,
        'category': category,
        'status': 'open',
        **target,
    }
    existing = ContentFlag.query.filter_by(**lookup).first()
    if existing is not None:
        return FlagResult(flag=existing, created=False)
    flag = ContentFlag(**lookup, detail=clean_detail or None)
    db.session.add(flag)
    db.session.commit()
    audit(
        'content_flag.create', conv_id=conversation.id,
        target_type=content_type, target_id=target_id, category=category,
    )
    return FlagResult(flag=flag, created=True)
