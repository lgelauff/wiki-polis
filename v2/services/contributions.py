"""Private participation counts (#483). No cross-consultation profile is saved."""

from collections import Counter
from copy import deepcopy

from db import (Argument, CommandReceipt, FeaturedStatement, Participant, Participation,
                PublishedReport, RecognitionLink, db)
from services import reporting_rules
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


def _submissions(participant_id, participations):
    """The quota ledger holds originals. Add completed rewordings without
    reading draft text. Statement ids are local to the Explore round."""
    authored = {part.conversation_id: set(part.new_stmt_ids or []) for part in participations}
    rewordings = (
        db.session.query(CommandReceipt.conversation_id,
                         CommandReceipt.response['statementId'].as_integer())
        .filter(CommandReceipt.participant_id == participant_id,
                CommandReceipt.conversation_id.in_(authored),
                CommandReceipt.command == 'statement.create',
                CommandReceipt.state == 'completed',
                CommandReceipt.response['kind'].as_string() == 'derivative')
    )
    for cid, tid in rewordings:
        if type(tid) is int:
            authored[cid].add(tid)
    return authored


def _rounds_and_subjects(participant, conversations, subject):
    """Use one subject per consultation. Reject ambiguous round mappings."""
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
    return rounds, subjects


def _reactions(polis, rounds, subjects):
    """Combine the two rounds only when both configured counts are known."""
    counts = polis.get_own_reaction_counts(subjects) if subjects else {}
    return {cid: sum(counts[z] for z in keys) if all(z in counts for z in keys) else None
            for cid, keys in rounds.items()}


def _published_selections(ids):
    """Only the current public version can establish that a selection was published."""
    latest = (db.select(db.func.max(PublishedReport.id))
              .where(PublishedReport.conversation_id.in_(ids))
              .group_by(PublishedReport.conversation_id))
    reports = (db.session.query(PublishedReport.conversation_id, PublishedReport.id,
                                PublishedReport.public_payload, PublishedReport.full_payload['moderation'])
               .filter(PublishedReport.id.in_(latest)))
    for cid, version, report, moderation in reports:
        if (not isinstance(report, dict) or report.get('publication') != 'final'
                or not reporting_rules.supports_stored_cohort(moderation, report.get('moderation'))
                or report.get('resultsAvailable') is not True
                or not isinstance(report.get('statements'), list)):
            continue
        for row in report['statements']:
            if not isinstance(row, dict):
                continue
            selection, tid = row.get('featuredStatementId'), row.get('statementId')
            statement = row.get('statement')
            if (type(selection) is int and type(tid) is int
                    and isinstance(statement, str) and statement.strip()):
                yield (cid, selection, tid), (version, statement)


def featured_candidates(conversations, subjects, authored):
    """Confirmation is private. Match the author's submissions to a published
    selection, then verify authorship and current approval in Polis (#486)."""
    eligible = {c.id: c for c in conversations
                if c.closed_at and authored[c.id] and c.polis_id in subjects
                and reporting_rules.supports_snapshot_cohort(c.report_filter_snapshot)}
    if not eligible:
        return {}
    selections = (db.session.query(FeaturedStatement.conversation_id, FeaturedStatement.id,
                                   FeaturedStatement.polis_statement_id,
                                   FeaturedStatement.phase6_polis_statement_id)
                  .filter(FeaturedStatement.conversation_id.in_(eligible),
                          FeaturedStatement.confirmed_by_admin.is_(True)))
    own = {}
    for cid, selection, tid, informed_tid in selections:
        if tid not in authored[cid]:
            continue
        conv = eligible[cid]
        informed = conv.phase6_polis_conversation_id
        if (informed is None) != (informed_tid is None):
            continue
        if informed is not None and informed not in subjects:
            continue
        own[cid, selection, tid] = (conv.polis_id, tid, informed, informed_tid)
    if not own:
        return {}
    published = _published_selections({cid for cid, _, _ in own})
    return {key: (own[key], preview) for key, preview in published if key in own}


def own_contributions(participant: Participant, *, polis, subject, phases, link) -> dict:
    """Return only the caller's real consultations, public navigation and counts."""
    joined = own_consultations(participant)
    if not joined:
        return {'consultations': []}
    conversations = [conv for _, conv in joined]
    ids = [conv.id for conv in conversations]
    arguments = _arguments(participant.id, ids)
    authored = _submissions(participant.id, (part for part, _ in joined))
    rounds, subjects = _rounds_and_subjects(participant, conversations, subject)
    reactions = _reactions(polis, rounds, subjects)
    matches = featured_candidates(conversations, subjects, authored)
    candidates = [pair for pair, _ in matches.values()]
    featured = polis.get_own_featured_rounds(candidates, subjects) if candidates else set()
    # Existing links must remain revocable even if the statement is no longer visible.
    shared = {pid for pid, in db.session.query(RecognitionLink.participation_id).filter(
        RecognitionLink.participation_id.in_([part.id for part, _ in joined]))}
    return {'consultations': [{
        'title': conv.title,
        'href': link(conv.slug),
        'phases': sorted(phases(conv)),
        'paused': bool(conv.paused),
        **({'statementFeatured': True} if conv.polis_id in featured else {}),
        **({'recognitionSlug': conv.slug} if conv.polis_id in featured or part.id in shared else {}),
        'counts': {
            'reactions': reactions[conv.id],
            'statements': len(authored[conv.id]),
            'arguments': arguments.get(conv.id, 0),
        },
    } for part, conv in joined]}


def mark_report_contributions(payload: dict, participation: Participation, *, built_at=None) -> None:
    """Mark only the signed-in reader's published numbers, on a private copy (#730).

    A report holds argument text in ranked order, without ids. Match an author's
    existing argument to a unique entry on the same side of the same selection.
    If the published copy or the source has duplicate text, omit that mark.
    """
    if (payload.get('publication') != 'final' or not payload.get('resultsAvailable')
            or (payload.get('moderation') or {}).get('excludedParticipants') != 0):
        return
    cid = participation.conversation_id
    submitted = _submissions(participation.participant_id, [participation])[cid]
    if submitted and payload.get('statementFamilies'):
        # The live report may reuse the aggregate family tree across readers.
        payload['statementFamilies'] = deepcopy(payload['statementFamilies'])
        for family in payload['statementFamilies']['list']:
            for wording in family['wordings']:
                if not wording['seed'] and wording['number'] in submitted:
                    wording['viewerSubmitted'] = True
    argued = {}
    for item in payload['statements']:
        if item.get('statementId') in submitted:
            item['viewerSubmitted'] = True
        if item.get('featuredStatementId') is not None and any((item.get('arguments') or {}).values()):
            argued[item['featuredStatementId']] = item
    if not argued:
        return
    rows = (db.session.query(FeaturedStatement.id, FeaturedStatement.polis_statement_id,
                             Argument.side, Argument.body, Argument.hidden, Argument.created_at,
                             (Argument.proposer_pseudonym == participation.pseudonym))
            .join(Argument, Argument.featured_statement_id == FeaturedStatement.id)
            .filter(FeaturedStatement.conversation_id == cid, FeaturedStatement.id.in_(argued))
            .all())
    duplicates = Counter((fid, side, body) for fid, _, side, body, *_ in rows)
    for fid, tid, side, body, hidden, created_at, mine in rows:
        item = argued[fid]
        if (not mine or hidden or tid != item.get('statementId') or duplicates[fid, side, body] != 1
                or (built_at is not None and (not created_at or created_at > built_at))):
            continue
        column = 'for' if side == 'pro' else 'against'
        texts = item['arguments'][column]
        if texts.count(body) == 1:
            item.setdefault('viewerArguments', {})[column] = texts.index(body)
