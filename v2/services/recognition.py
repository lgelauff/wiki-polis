"""Unlisted, per-statement sharing (#486). Only the author can issue a link."""
import hmac
import json
import re
import secrets

from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from db import RecognitionLink, db
from services.contributions import _rounds_and_subjects, _submissions, featured_candidates
from services.identity import has_wikimedia_identity, own_consultations


def _previews(participant, joined, part, conv, *, polis, subject, secret, check_cohort):
    """Reuse the home page's checks, then insist on a match for each individual row."""
    check_cohort(conv.report_filter_snapshot)
    _, subjects = _rounds_and_subjects(participant, [c for _, c in joined], subject)
    candidates = featured_candidates([conv], subjects, _submissions(participant.id, [part]))
    if not candidates:
        return {}
    verified = polis.get_own_featured_matches([pair for pair, _ in candidates.values()], subjects)
    rows = {}
    for (_, selection, _), (pair, (version, statement)) in candidates.items():
        if pair[:2] not in verified:
            continue
        content = dict(username=participant.mw_username, title=conv.title, statement=statement)
        # Bind the click to what was previewed. No name or text copied into the grant.
        data = json.dumps(['recognition-v1', part.id, selection, version, content],
                          sort_keys=True).encode()
        digest = hmac.digest(secret, data, 'sha256').hex()
        rows[selection] = dict(selectionId=selection, content=content, preview=digest)
    return rows


def _member(joined, slug):
    for part, conv in joined:
        if conv.slug == slug:
            return part, conv
    raise NotFound()


def _action(body):
    if (not isinstance(body, dict) or type(body.get('selectionId')) is not int
            or not 0 < body['selectionId'] <= 2**31 - 1):
        raise BadRequest()
    if body.get('action') == 'revoke' and set(body) == {'action', 'selectionId'}:
        return 'revoke'
    if (body.get('action') == 'share' and body.get('confirmDisclosure') is True
            and set(body) == {'action', 'selectionId', 'preview', 'confirmDisclosure'}
            and isinstance(body['preview'], str) and re.fullmatch('[a-f0-9]{64}', body['preview'])):
        return 'share'
    raise BadRequest()


def manage_links(participant, slug, *, write, body, **checks):
    joined = own_consultations(participant)
    part, conv = _member(joined, slug)
    action = _action(body) if write else None
    own = RecognitionLink.query.filter_by(participation_id=part.id)
    if action == 'revoke':
        # No dependency on Polis or publication state for withdrawal.
        own.filter_by(selection_id=body['selectionId']).delete()
        db.session.commit()
        return
    rows = _previews(participant, joined, part, conv, **checks)
    if action == 'share':
        selection = body['selectionId']
        if selection not in rows or not hmac.compare_digest(rows[selection]['preview'], body['preview']):
            raise Conflict()
        existing = own.filter_by(selection_id=selection).one_or_none()
        if existing:
            if existing.preview != body['preview']:
                raise Conflict()
            return
        db.session.add(RecognitionLink(participation_id=part.id, selection_id=selection,
                                       token=secrets.token_hex(24), preview=body['preview']))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise Conflict() from None
        return
    for grant in own:
        row = rows.setdefault(grant.selection_id, {'selectionId': grant.selection_id})
        row['shared'] = True
        if row.get('preview') == grant.preview:
            row['token'] = grant.token
    return {'items': list(rows.values())}


def read_link(token, **checks):
    if not re.fullmatch('[a-f0-9]{48}', token or ''):
        raise NotFound()
    grant = RecognitionLink.query.filter_by(token=token).one_or_none()
    if not grant:
        raise NotFound()
    part = grant.participation
    participant = part.participant
    if not has_wikimedia_identity(participant) or participant.conversation_id is not None:
        raise NotFound()
    joined = own_consultations(participant)
    part, conv = _member(joined, part.conversation.slug)
    row = _previews(participant, joined, part, conv, **checks).get(grant.selection_id)
    if not row or not hmac.compare_digest(grant.preview, row['preview']):
        raise NotFound()
    return row['content']
