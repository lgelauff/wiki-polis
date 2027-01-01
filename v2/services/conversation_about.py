"""Conversation About read model shared by participant HTML and API adapters."""

from collections.abc import Callable
from dataclasses import dataclass

from db import (Argument, ArgumentVote, Conversation, FeaturedStatement,
                Participant, Participation, db)
from services import moderation_log
from services.arguments_version import uses_beta
from services.markdown_text import render_markdown
from services.reporting_rules import participant_count
from services.conversation_lanes import participant_can_act, scheduled_transition


def _personal_contributions(conv: Conversation, participation: Participation,
                            participant: Participant, polis_client,
                            participant_subject: Callable[[Participant, Conversation], str | None],
                            ) -> dict:
    arguments_added = (
        db.session.query(db.func.count(Argument.id))
        .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
        .filter(
            FeaturedStatement.conversation_id == conv.id,
            Argument.proposer_pseudonym == participation.pseudonym,
        )
        .scalar() or 0
    )
    arguments_rated = (
        db.session.query(db.func.count(ArgumentVote.id))
        .join(Argument, ArgumentVote.argument_id == Argument.id)
        .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
        .filter(
            FeaturedStatement.conversation_id == conv.id,
            ArgumentVote.participant_id == participant.id,
        )
        .scalar() or 0
    )
    statement_progress = None
    try:
        progress = polis_client.get_statement_progress_bulk(
            {conv.polis_id: participant_subject(participant, conv)},
        )
        if progress:
            statement_progress = progress.get(conv.polis_id)
    except Exception:
        # About remains useful when the optional Polis stats connection is unavailable.
        statement_progress = None
    return {
        'statementsSuggested': len(participation.new_stmt_ids or []),
        'statementVotes': statement_progress.get('voted') if statement_progress else None,
        'statementVotesAvailable': statement_progress is not None,
        'argumentsAdded': int(arguments_added),
        'argumentsRated': int(arguments_rated),
    }


@dataclass
class ConversationAbout:
    conversation: Conversation
    participation: Participation | None
    phases: list[dict]
    outputs: list[dict]
    statistics: dict | None
    personal: dict | None
    moderation_log_count: int | None
    can_moderate: bool

    def to_api(self, *, self_link: str, conversation_link: str,
               moderation_log_link: str, show_description: bool) -> dict:
        return {
            'slug': self.conversation.slug,
            'title': self.conversation.title,
            'space': 'demo' if self.conversation.access_policy == 'demo' else 'real',
            'descriptionHtml': (render_markdown(self.conversation.intro_text) or None
                                if show_description else None),
            'outroHtml': (render_markdown(self.conversation.outro_text) or None
                          if show_description else None),
            'status': ('archived' if not self.conversation.active else
                       'paused' if self.conversation.paused else 'open'),
            'phases': self.phases,
            'scheduledTransition': scheduled_transition(self.conversation),
            'pseudonym': self.participation.pseudonym if self.participation else None,
            'statistics': self.statistics,
            'personal': self.personal,
            'outputs': [
                {
                    'key': item['key'],
                    'label': item['label'],
                    'status': item['status'],
                    'ready': bool(item['ready']),
                    'href': item.get('href'),
                }
                for item in self.outputs
            ],
            'moderation': (
                {'eventCount': self.moderation_log_count, 'href': moderation_log_link}
                if (self.participation or self.conversation.closed_at
                    or self.moderation_log_count is not None) else None
            ),
            'capabilities': {
                'participate': bool(self.participation) and participant_can_act(
                    active=self.conversation.active,
                    paused=self.conversation.paused,
                    phases={item['key'] for item in self.phases},
                ),
                'moderate': self.can_moderate,
            },
            'links': {'self': self_link, 'conversation': conversation_link},
        }


def build_conversation_about(
    *,
    conversation: Conversation,
    participant: Participant | None,
    participation: Participation | None,
    active_phases: Callable[[Conversation], set[str]],
    phase_labels: dict[str, str],
    output_items: Callable[[Conversation], list[dict]],
    polis_client,
    participant_subject: Callable[[Participant, Conversation], str | None],
    can_moderate: bool,
    moderation_log_staff: bool = False,
) -> ConversationAbout:
    """``moderation_log_staff``: the viewer holds a moderator or organizer role on this
    consultation. They see the moderation-log count without joining (owner Q121); a site
    admin without such a role does not (owner Q110)."""
    phase_keys = active_phases(conversation)
    ordered_phase_keys = [key for key in phase_labels if key in phase_keys]
    ordered_phase_keys.extend(sorted(phase_keys - set(ordered_phase_keys)))
    phases = [
        {'key': key, 'label': phase_labels.get(key, key.replace('_', ' ').title())}
        for key in ordered_phase_keys
    ]
    statistics = None
    if participation or conversation.closed_at:
        def polis_stats(zinvite):
            try:
                return polis_client.get_polis_stats(zinvite) or {}
            except Exception:
                return {}

        initial = polis_stats(conversation.polis_id)
        exact = conversation.closed_at is not None
        statistics = {'participants': participant_count(initial.get('n_participants'), exact=exact)}
        if conversation.phase6_polis_conversation_id:
            informed = polis_stats(conversation.phase6_polis_conversation_id)
            statistics['informedParticipants'] = participant_count(informed.get('n_participants'), exact=exact)
        if participation:
            # Before close, nothing may tell participants that the organizers added reasons
            # (#400): the count is then that of the list they see, and the number of writers
            # is left out, since the two together would show it.
            unmarked = uses_beta(conversation) and not exact
            argument_counts = (
                db.session.query(
                    db.func.count(Argument.id),
                    db.func.count(db.distinct(Argument.proposer_pseudonym)),
                )
                .join(FeaturedStatement, Argument.featured_statement_id == FeaturedStatement.id)
                .filter(
                    FeaturedStatement.conversation_id == conversation.id,
                    Argument.hidden.is_(False),
                    db.true() if unmarked else Argument.proposer_pseudonym.isnot(None),
                )
                .one()
            )
            statistics.update(
                statementVotes=initial.get('n_votes'),
                statements=initial.get('n_statements'),
                arguments=int(argument_counts[0] or 0),
            )
            if not unmarked:
                statistics['argumentContributors'] = participant_count(
                    int(argument_counts[1] or 0), exact=exact)
    personal = (
        _personal_contributions(
            conversation, participation, participant, polis_client, participant_subject,
        )
        if participation and participant else None
    )
    # The same rule as the log's rows, so the count says how many rows the page lists.
    moderation_log_count = (
        moderation_log.listed_count(conversation.id)
        if participation or moderation_log_staff else None
    )
    return ConversationAbout(
        conversation=conversation,
        participation=participation,
        phases=phases,
        outputs=output_items(conversation),
        statistics=statistics,
        personal=personal,
        moderation_log_count=moderation_log_count,
        can_moderate=can_moderate,
    )
