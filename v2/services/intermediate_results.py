"""Participant-safe Phase 2 clustering presentation contract."""

from services import reporting_rules


def build_intermediate_results(
    *, conversation, results: dict | None, polis_stats: dict | None,
    self_link: str, conversation_link: str,
    about_link: str,
) -> dict:
    """Project the live initial-round results without upstream identifiers."""
    participant_count = (
        int(polis_stats['n_participants'])
        if polis_stats and isinstance(polis_stats.get('n_participants'), int)
        else None
    )
    payload = {
        'slug': conversation.slug,
        'title': conversation.title,
        'state': 'ready' if results else 'pending',
        'participantCount': reporting_rules.participant_count(participant_count, exact=False),
        'smallSample': bool(
            results and results.get('smallSample')
        ),
        'consensus': (results or {}).get('consensus', []),
        'groups': (results or {}).get('groups', []),
        'breakingPoints': (results or {}).get('breakingPoints', []),
        'links': {
            'self': self_link,
            'conversation': conversation_link,
            'about': about_link,
        },
    }
    # Staging only (#741): groups shown with lowered minimums say so, like the report.
    lowered = reporting_rules.lowered_minimums()
    if lowered:
        payload['lowerMinimums'] = lowered
    return payload
