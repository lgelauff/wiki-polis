"""Private consultation labels for the admin console (#499, #500)."""

from dataclasses import dataclass
from datetime import timezone
from typing import Callable

from sqlalchemy.exc import IntegrityError

from db import ConsultationCounts, ConsultationLabel, Conversation, ConversationLabel, db
from services.conversation_lanes import ACTION_PHASES

COLOURS = ('blue', 'green', 'purple', 'orange', 'red', 'teal',
           'pink', 'indigo', 'lime', 'brown', 'gold', 'cyan')
_THRESHOLDS = (10, 20, 50, 100, 250, 500, 1000)
_RESPONSE_THRESHOLDS = _THRESHOLDS + (2500, 10000)


def threshold(count, *, responses=False):
    steps = _RESPONSE_THRESHOLDS if responses else _THRESHOLDS
    return next((step for step in reversed(steps) if count >= step), None)


def automatic_labels(conversation, phases, snapshot):
    active = conversation.active and not conversation.paused and not conversation.closed_at
    return {
        'phases': sorted(ACTION_PHASES.intersection(phases)) if active else [],
        'sizes': {
            'participants': threshold(snapshot.participants),
            'statements': threshold(snapshot.statements),
            'responses': threshold(snapshot.responses, responses=True),
            'takenAt': snapshot.taken_at.replace(tzinfo=timezone.utc).isoformat(),
        } if snapshot else None,
    }


def _label(row):
    return {'id': row.id, 'name': row.name, 'kind': row.kind, 'colour': row.colour,
            'description': row.description}


def all_labels():
    return [_label(row) for row in ConsultationLabel.query.order_by(
        ConsultationLabel.kind, ConsultationLabel.name_key)]


def snapshots_by_id(ids):
    return {row.conversation_id: row for row in ConsultationCounts.query.filter(
        ConsultationCounts.conversation_id.in_(ids))}


def visible_labels(conversations, *, site_admin, phases, snapshots=None):
    """Only call with authorized conversations. Two bulk reads, no Polis calls."""
    by_id = {conv.id: conv for conv in conversations}
    if not by_id:
        return {}
    if snapshots is None:
        snapshots = snapshots_by_id(by_id)
    result = {
        cid: {'labels': [], 'automaticLabels': automatic_labels(conv, phases(conv), snapshots.get(cid))}
        for cid, conv in by_id.items()
    }
    query = db.session.query(ConversationLabel.conversation_id, ConsultationLabel).join(
        ConsultationLabel, ConsultationLabel.id == ConversationLabel.label_id,
    ).filter(ConversationLabel.conversation_id.in_(by_id))
    if not site_admin:
        query = query.filter(ConsultationLabel.kind == 'shared')
    for cid, row in query.order_by(ConsultationLabel.kind, ConsultationLabel.name_key):
        result[cid]['labels'].append(_label(row))
    return result


class InvalidLabel(ValueError):
    pass


class DuplicateLabel(ValueError):
    pass


class StaleLabelSelection(ValueError):
    pass


class SharingUnconfirmed(ValueError):
    pass


def _positive_id(value):
    return type(value) is int and 0 < value <= 2147483647


def _one_line(value, limit):
    return (isinstance(value, str) and len(value) <= limit and '\x00' not in value
            and not any(0xd800 <= ord(char) <= 0xdfff for char in value)
            and (not value or value.splitlines() == [value]))


def _conversation(cid):
    return Conversation.query.filter_by(id=cid).with_for_update().first_or_404()


@dataclass
class LabelCommands:
    actor_id: int | None
    audit: Callable

    def save(self, body, label_id=None):
        create = label_id is None
        extra = 'conversationId' if create else 'shareConfirmed'
        if (not isinstance(body, dict)
                or body.keys() - {'name', 'kind', 'colour', 'description', extra}
                or not _one_line(body.get('name'), 50) or not body['name'].strip()
                or not _one_line(body.get('description', ''), 255)
                or body.get('kind') not in ('shared', 'site_admin')
                or body.get('colour') not in COLOURS
                or ('conversationId' in body and not _positive_id(body['conversationId']))
                or type(body.get('shareConfirmed', False)) is not bool):
            raise InvalidLabel()
        # Create-and-apply is one transaction. Lock in the same order as replace().
        conv = _conversation(body['conversationId']) if 'conversationId' in body else None
        label = (ConsultationLabel(created_by=self.actor_id) if create else
                 ConsultationLabel.query.filter_by(id=label_id).with_for_update().first_or_404())
        old_kind = label.kind
        if old_kind == 'site_admin' and body['kind'] == 'shared' and not body.get('shareConfirmed'):
            raise SharingUnconfirmed()
        label.name = body['name'].strip()
        label.name_key = label.name.casefold()
        label.kind = body['kind']
        label.colour = body['colour']
        label.description = body.get('description', '')
        db.session.add(label)
        try:
            db.session.flush()
        except IntegrityError as exc:
            db.session.rollback()
            raise DuplicateLabel() from exc
        label_id = label.id
        if conv:
            db.session.add(ConversationLabel(conversation_id=conv.id, label_id=label_id))
        db.session.commit()
        self.audit('label.create' if create else 'label.update', target_type='label',
                   target_id=label_id, kind=body['kind'], previous_kind=old_kind)
        if conv:
            self.audit('conversation.labels', conv_id=conv.id, added=[label_id], removed=[])
        return label_id

    def delete(self, label_id):
        label = ConsultationLabel.query.filter_by(id=label_id).with_for_update().first_or_404()
        removed = ConversationLabel.query.filter_by(label_id=label_id).delete()
        db.session.delete(label)
        db.session.commit()
        self.audit('label.delete', target_type='label', target_id=label_id, count=removed)

    def replace(self, conversation_id, body):
        if not isinstance(body, dict) or set(body) != {'labelIds', 'expectedLabelIds'}:
            raise InvalidLabel()
        for values in body.values():
            if (not isinstance(values, list) or not all(_positive_id(i) for i in values)
                    or len(values) != len(set(values))):
                raise InvalidLabel()
        ids = set(body['labelIds'])
        _conversation(conversation_id)
        if len(ConsultationLabel.query.filter(
                ConsultationLabel.id.in_(ids)).with_for_update().all()) != len(ids):
            raise InvalidLabel()
        links = ConversationLabel.query.filter_by(conversation_id=conversation_id)
        current = {row.label_id for row in links.with_for_update()}
        if current != set(body['expectedLabelIds']):
            raise StaleLabelSelection()
        added, removed = sorted(ids - current), sorted(current - ids)
        if removed:
            links.filter(ConversationLabel.label_id.in_(removed)).delete()
        db.session.add_all(ConversationLabel(conversation_id=conversation_id, label_id=i)
                           for i in added)
        db.session.commit()
        if added or removed:
            self.audit('conversation.labels', conv_id=conversation_id, added=added, removed=removed)
