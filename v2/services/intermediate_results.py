"""Participant-safe Phase 2 clustering presentation contract."""

from services import reporting_rules


def build_intermediate_results(
    *, conversation, results: dict | None, polis_stats: dict | None,
    recomputing: bool, self_link: str, conversation_link: str,
    about_link: str,
) -> dict:
    """Project the live initial-round results without upstream identifiers."""
    participant_count = (
        int(polis_stats['n_participants'])
        if polis_stats and isinstance(polis_stats.get('n_participants'), int)
        else None
    )
    state = 'ready' if results else 'recomputing' if recomputing else 'pending'
    return {
        'slug': conversation.slug,
        'title': conversation.title,
        'state': state,
        'participantCount': reporting_rules.participant_count(participant_count, exact=False),
        'smallSample': bool(
            results and results.get('smallSample')
        ),
        'consensus': (results or {}).get('consensus', []),
        'groups': (results or {}).get('groups', []),
        'links': {
            'self': self_link,
            'conversation': conversation_link,
            'about': about_link,
        },
    }
