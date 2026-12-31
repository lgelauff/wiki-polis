"""Read-only rehearsal of version 1 → 2 identity continuity (#96)."""

from collections import Counter

from db import ACCOUNT_KIND_WIKIMEDIA, Conversation, Participant, Participation, db
from services.identity import PRACTICE

_BATCH = 200


def continuity_inventory(*, polis, derive, subject):
    """Use the live key derivation and issuer. A missing round is never a success.

    A row in the two published, issuer-scoped mappings is necessary for current
    wiki-polis queries. This cannot prove how the external login resolver behaves.
    """
    counts = Counter(legacy_accounts=0, memberships=0, rounds=0, verified=0,
                     missing_account_id=0, unknown_versions=0, local_collisions=0,
                     unmapped_accounts=0, repeated_rounds=0)
    pending = []

    def check_batch():
        outcomes = polis.check_identity_continuity(pending.copy())
        if outcomes is None:
            raise RuntimeError('No verified result')
        counts.update(outcomes)
        pending.clear()

    accounts = Participant.query.filter_by(account_kind=ACCOUNT_KIND_WIKIMEDIA, is_demo=False)
    counts['unknown_versions'] = accounts.filter(Participant.xid_key_version.not_in((1, 2))).count()
    # Find potential local collisions without reading any display names or codes.
    used = {value for value, in db.session.query(Participant.xid)}
    rounds = Counter(key for pair in db.session.query(
        Conversation.polis_id, Conversation.phase6_polis_conversation_id)
        for key in pair if key)
    legacy = (accounts.filter_by(xid_key_version=1)
              .with_entities(Participant.id, Participant.mw_user_id, Participant.xid))
    proposed = {}
    for pid, wiki_id, old in legacy:
        counts['legacy_accounts'] += 1
        if wiki_id is None:
            counts['missing_account_id'] += 1
            continue
        new = derive(f'mw:{wiki_id}')
        if new in used:
            counts['local_collisions'] += 1
            continue
        used.add(new)
        proposed[pid] = old, new

    if proposed:
        memberships = (db.session.query(Participation.participant_id, Conversation.id,
                                        Conversation.polis_id, Conversation.phase6_polis_conversation_id)
                       .join(Conversation, Conversation.id == Participation.conversation_id)
                       .filter(Conversation.access_policy != PRACTICE,
                               Participation.participant_id.in_(proposed)))
        checked = set()
        for row in memberships:
            checked.add(row.participant_id)
            counts['memberships'] += 1
            before, after = (subject(xid, row) for xid in proposed[row.participant_id])
            for key in (row.polis_id, row.phase6_polis_conversation_id):
                if key is None:
                    continue
                counts['rounds'] += 1
                if rounds[key] != 1:
                    counts['repeated_rounds'] += 1
                    continue
                pending.append((key, before, after))
                if len(pending) == _BATCH:
                    check_batch()
        counts['unmapped_accounts'] = len(proposed.keys() - checked)
        if pending:
            check_batch()
    counts['blockers'] = (counts['missing_account_id'] + counts['unknown_versions']
                          + counts['local_collisions'] + counts['unmapped_accounts']
                          + counts['rounds'] - counts['verified'])
    return dict(counts)
