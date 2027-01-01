"""Participant-facing conversation lane projections shared by HTML and JSON."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timezone
from typing import Literal

from sqlalchemy.orm import joinedload

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, Conversation, ConversationBan, ConversationInvite,
                EligibilityVerdict, Participant, Participation, db)
from polis_admin import _OWN_VOTES_TIMEOUT_MS
from services.access import (check_access, conversation_gating_type,
                             is_gated_conversation)
from services.argument_mapping import argument_tasks
from services.arguments_version import uses_beta
from services.reasons import reason_tasks
from services.informed_voting import votable_statement_ids

ConversationBucket = Literal['needs_attention', 'caught_up', 'inactive', 'archived']

ACTION_PHASES = frozenset({'submission', 'argument_mapping', 'informed_voting'})


def participant_can_act(*, active: bool, paused: bool,
                        phases: set[str] | frozenset[str]) -> bool:
    """Return whether participant-facing work is open in the current state."""
    return active and not paused and bool(set(phases) & ACTION_PHASES)


def classify_joined_conversation(
    *,
    active: bool,
    paused: bool,
    phases: set[str] | frozenset[str],
    statements_remaining: int | None,
    arguments_done: bool | None = None,
    informed_done: bool | None = None,
) -> ConversationBucket:
    """Classify an open record by what its participant can do right now.

    Caught up when every open action phase is done (#519): Explore with no statements
    left, Arguments as the argument tab's "all done", the informed opinion with an
    informed vote on every featured statement. A phase whose signal is unknown (None)
    is not done, so the consultation stays in ``needs_attention``.
    """
    if not active:
        return 'archived'
    action_phases = set(phases) & ACTION_PHASES
    if paused or not action_phases:
        return 'inactive'
    done = {
        'submission': statements_remaining == 0,
        'argument_mapping': arguments_done is True,
        'informed_voting': informed_done is True,
    }
    if all(done[phase] for phase in action_phases):
        return 'caught_up'
    return 'needs_attention'


def scheduled_transition(conv: Conversation) -> dict | None:
    at = conv.scheduled_transition_at
    target = conv.scheduled_transition_target
    if at is None or not target or conv.scheduled_transition_frozen:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    labels = {
        'submission': 'Explore',
        'featured_selection': 'Featured selection',
        'argument_mapping': 'Arguments',
        'cleanup': 'Cleanup',
        'informed_voting': 'Informed vote',
        'public_results': 'Report',
        'closed': 'Closed',
    }
    return {
        'at': at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'target': target,
        'targetLabel': labels.get(target, target.replace('_', ' ').title()),
    }


@dataclass
class ConversationLane:
    """Canonical lane state; adapters choose HTML context or browser DTO."""

    space: Literal['real', 'demo']
    authenticated: bool
    public_conversations: list[Conversation] = field(default_factory=list)
    attention_joined: list[Conversation] = field(default_factory=list)
    caught_up_joined: list[Conversation] = field(default_factory=list)
    inactive_joined: list[Conversation] = field(default_factory=list)
    archived_joined: list[Conversation] = field(default_factory=list)
    available: list[Conversation] = field(default_factory=list)
    moderating: list[Conversation] = field(default_factory=list)
    pseudonym_map: dict[int, Participation] = field(default_factory=dict)
    signals_map: dict[int, dict] = field(default_factory=dict)

    def to_api(self, *, conversation_link: Callable[[str], str],
               about_link: Callable[[str], str],
               explore_link: Callable[[str], str],
               arguments_link: Callable[[str], str],
               informed_voting_link: Callable[[str], str],
               results_link: Callable[[str], str],
               reveal_link: Callable[[str], str],
               admin_link: Callable[[int], str]) -> dict:
        moderated_ids = {conv.id for conv in self.moderating}

        def card(conv: Conversation, relationship: str,
                 bucket: ConversationBucket | None = None) -> dict:
            signal = self.signals_map.get(conv.id, {})
            participation = self.pseudonym_map.get(conv.id)
            phases = sorted(signal.get('phases', set()))
            action_open = participant_can_act(
                active=conv.active, paused=conv.paused, phases=set(phases),
            )
            outputs = [
                {
                    'key': item['key'],
                    'label': item['label'],
                    'status': item['status'],
                    'symbol': item['symbol'],
                    'tooltip': item['tooltip'],
                    'pending': item['pending'],
                    'ready': bool(item['ready']),
                    'href': item.get('href'),
                }
                for item in signal.get('outputs', [])
            ]
            reveal = signal.get('reveal')
            closed_at = conv.closed_at
            if closed_at is not None:
                closed_at = (
                    closed_at if closed_at.tzinfo
                    else closed_at.replace(tzinfo=timezone.utc)
                ).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
            links = {
                'self': conversation_link(conv.slug),
                'about': about_link(conv.slug),
            }
            if relationship == 'joined' and action_open and 'submission' in phases:
                links['explore'] = explore_link(conv.slug)
            if relationship == 'joined' and action_open and 'argument_mapping' in phases:
                links['arguments'] = arguments_link(conv.slug)
            if relationship == 'joined' and action_open and 'informed_voting' in phases:
                links['informedVoting'] = informed_voting_link(conv.slug)
            if relationship == 'joined' and any(
                output['ready'] and output['key'] in {'preliminary-results', 'report'}
                for output in outputs
            ):
                links['results'] = results_link(conv.slug)
            if relationship == 'joined' and signal.get('reveal') is not None:
                links['identityReveal'] = reveal_link(conv.slug)
            if conv.id in moderated_ids:
                links['admin'] = admin_link(conv.id)
            return {
                'slug': conv.slug,
                'title': conv.title,
                'relationship': relationship,
                'participantState': bucket,
                'pseudonym': participation.pseudonym if participation else None,
                'status': ('archived' if not conv.active else
                           'paused' if conv.paused else 'open'),
                'closedAt': closed_at,
                'phases': phases,
                'statementsRemaining': signal.get('statements_remaining'),
                **({'tasks': {key: count for key, count in signal.get('tasks', {}).items() if count > 0}}
                   if relationship == 'joined' else {}),
                'scheduledTransition': scheduled_transition(conv),
                'reveal': ({
                    'state': reveal['state'],
                    'daysRemaining': reveal['days_left'],
                } if reveal else None),
                'outputs': outputs,
                'capabilities': {
                    'join': relationship == 'available' and self.authenticated,
                    'participate': relationship == 'joined' and action_open,
                    'moderate': conv.id in moderated_ids,
                },
                'links': links,
            }

        joined_groups = {
            'needsAttention': [card(c, 'joined', 'needs_attention')
                               for c in self.attention_joined],
            'caughtUp': [card(c, 'joined', 'caught_up') for c in self.caught_up_joined],
            'inactive': [card(c, 'joined', 'inactive') for c in self.inactive_joined],
            'archived': [card(c, 'joined', 'archived') for c in self.archived_joined],
        }
        public = self.public_conversations if not self.authenticated else self.available
        return {
            'space': self.space,
            'authenticated': self.authenticated,
            'groups': {
                **joined_groups,
                'available': [card(c, 'available') for c in public],
                'moderating': [card(c, 'moderating') for c in self.moderating],
            },
        }


def _not_gated_sql():
    """Rows ``is_gated_conversation`` calls not gated (and not practice), as SQL.

    Only a pre-filter: ``_listed`` decides. Too narrow here hides a consultation; it can
    never list one the rules exclude.
    """
    return db.and_(
        Conversation.gated.is_(False),
        db.or_(Conversation.gating_type.is_(None), Conversation.gating_type == ''),
        Conversation.access_policy == 'public',
    )


@dataclass(frozen=True)
class _StoredLinks:
    """What is stored about one account that the shared check could admit it from, when it
    has not joined (#405 part a): invitations by user id and roles (consultation ids), and
    passing verdicts (policy ids). Read in three queries for the whole overview.

    It only narrows which consultations the shared check is asked about, so the check
    never runs once per gated consultation. It admits nobody: the check still decides
    every listing that is not by Announce.
    """

    conversation_ids: frozenset[int] = frozenset()
    passed_policies: frozenset[str] = frozenset()

    @classmethod
    def load(cls, participant: Participant, role_conversation_ids: set[int]) -> '_StoredLinks':
        conversation_ids = set(role_conversation_ids)
        if participant.mw_user_id is not None:
            conversation_ids.update(
                conversation_id for (conversation_id,) in
                db.session.query(ConversationInvite.conversation_id)
                .filter(ConversationInvite.mw_user_id == participant.mw_user_id)
            )
        passed_policies = {
            policy_id for (policy_id,) in
            db.session.query(EligibilityVerdict.policy_id)
            .filter(EligibilityVerdict.participant_id == participant.id,
                    EligibilityVerdict.verdict == 'eligible')
        }
        return cls(frozenset(conversation_ids), frozenset(passed_policies))

    def sql(self):
        clauses = [Conversation.id.in_(self.conversation_ids or [0])]
        if self.passed_policies:
            clauses.append(db.and_(
                Conversation.gating_type == 'wiki_based',
                db.func.trim(Conversation.eligibility_event_id).in_(self.passed_policies),
            ))
        return db.or_(*clauses)

    def names(self, conv: Conversation) -> bool:
        if conv.id in self.conversation_ids:
            return True
        return (conversation_gating_type(conv) == 'wiki_based'
                and (conv.eligibility_event_id or '').strip() in self.passed_policies)


def _listed(conv: Conversation, participant: Participant | None, *,
            single_consultation_account: bool,
            joining_open: Callable[[Conversation], bool],
            stored_links: _StoredLinks) -> bool:
    """Whether the overview lists ``conv`` as one the viewer could join (#405 part a; owner
    B5-2/4/5). Only for consultations the viewer has not joined: joined ones are listed
    from the participation and never checked here.

    Listed when it is not gated; or it is announced and can still be joined (the join
    page's rule, as Q135: Announce stops listing it once the last participation phase has
    ended or it is closed); or the shared access check admits the viewer from what is
    stored. A gated consultation that Announce does not list and the account has no stored
    link to is not listed, without asking the check: it could only refuse. The check is
    read with ``live_check=False`` about someone who has not joined, which is the case in
    which it never asks canivote. An access-code account is listed only what the check
    admits it to, which is its own consultation: Announce lists it nothing.
    """
    still_open = joining_open(conv)
    if not single_consultation_account and is_gated_conversation(conv):
        if conv.announce and still_open:
            return True
        if not stored_links.names(conv):
            return False
    return check_access(
        conv, participant, live_check=False, participation_ended=not still_open,
    ).allowed


def _informed_remaining(conv: Conversation, subject: str | None,
                       polis_client, hidden_tids) -> tuple[int | None, bool]:
    """Remaining informed votes on visible cards using the deck’s completion rule (#519).
    None when it cannot be known: no cards, no subject, or the Polis
    lookup failed; then the consultation is not called caught up. The second value says
    whether the Polis lookup failed."""
    if not subject:
        return None, False
    answered = polis_client.get_voted_statements_for_participants(
        conv.phase6_polis_conversation_id, [subject], timeout_ms=_OWN_VOTES_TIMEOUT_MS)
    if answered is None:
        return None, True
    if subject not in answered:
        return None, False
    votable = votable_statement_ids(conv.id, hidden_tids=hidden_tids)
    return (len(votable - set(answered[subject])) if votable else None), False


def build_conversation_lane(
    *,
    demo: bool,
    username: str | None,
    participant: Participant | None,
    global_admin: bool,
    active_phases: Callable[[Conversation], set[str]],
    output_items: Callable[..., list[dict]],
    reveal_context: Callable[[Conversation, Participation | None], dict | None],
    polis_client,
    participant_subject: Callable[[Participant, Conversation], str | None],
    joining_open: Callable[[Conversation], bool],
) -> ConversationLane:
    """Load one demo/real lane and compute participant-facing state once."""
    # An access-code (voucher) account is signed in without a username (#368). It is listed
    # only its own consultation (owner B5-4), where it used to get the logged-out list.
    single_consultation_account = bool(
        not username and participant is not None
        and participant.account_kind == ACCOUNT_KIND_VOUCHER and not participant.is_demo
    )
    lane = ConversationLane(space='demo' if demo else 'real',
                            authenticated=bool(username) or single_consultation_account)
    if not lane.authenticated:
        query = Conversation.query.filter_by(active=True, paused=False)
        query = (query.filter_by(access_policy='demo') if demo else
                 query.filter(Conversation.access_policy != 'demo',
                              db.or_(_not_gated_sql(), Conversation.announce.is_(True))))
        lane.public_conversations = [
            conv for conv in query.order_by(Conversation.created_at.desc()).all()
            if demo or _listed(conv, None, single_consultation_account=False,
                               joining_open=joining_open, stored_links=_StoredLinks())
        ]
        lane.signals_map = {
            conv.id: {
                'phases': active_phases(conv),
                'outputs': output_items(conv, joined=False),
                'scheduled_transition': scheduled_transition(conv),
            }
            for conv in lane.public_conversations
        }
        return lane

    joined_parts = (
        Participation.query
        .options(joinedload(Participation.conversation))
        .filter_by(participant_id=participant.id).all()
        if participant else []
    )
    joined_ids = {part.conversation_id for part in joined_parts}
    lane_parts = [
        part for part in joined_parts
        if part.conversation and (part.conversation.access_policy == 'demo') == demo
    ]
    joined_conversations = [part.conversation for part in lane_parts]

    role_conversation_ids = {
        role.conversation_id
        for role in AdminRole.query.filter_by(participant_id=participant.id).all()
    } if participant else set()

    stored_links = _StoredLinks()
    available_query = Conversation.query.filter_by(active=True, paused=False)
    if single_consultation_account:
        available_query = available_query.filter(
            Conversation.id == participant.conversation_id,
            (Conversation.access_policy == 'demo' if demo
             else Conversation.access_policy != 'demo'),
        )
    elif demo:
        available_query = available_query.filter_by(access_policy='demo')
    else:
        candidates = [_not_gated_sql(), Conversation.announce.is_(True)]
        if participant:
            stored_links = _StoredLinks.load(participant, role_conversation_ids)
            candidates.append(stored_links.sql())
        available_query = available_query.filter(
            Conversation.access_policy != 'demo', db.or_(*candidates))
    # A consultation you moderate but have not joined is deliberately NOT removed from
    # `available`: that is the only place to join it. You moderate it, so its API card also
    # carries the admin link, which the home page shows only under "You moderate". A site admin
    # moderates everything.
    lane.available = [
        conv for conv in (available_query
                          .filter(~Conversation.id.in_(joined_ids or [0]))
                          .order_by(Conversation.created_at.desc()).all())
        if _listed(conv, participant,
                   single_consultation_account=single_consultation_account,
                   joining_open=joining_open, stored_links=stored_links)
    ]

    if participant:
        if global_admin:
            lane.moderating = Conversation.query.order_by(Conversation.created_at.desc()).all()
        elif role_conversation_ids:
            lane.moderating = Conversation.query.filter(
                Conversation.id.in_(role_conversation_ids),
            ).all()
    lane.moderating = [
        conv for conv in lane.moderating
        if (conv.access_policy == 'demo') == demo
    ]
    lane.pseudonym_map = {part.conversation_id: part for part in lane_parts}

    all_conversations = joined_conversations + lane.available
    submission_conversations = [
        conv for conv in joined_conversations if conv.phase_submission and conv.active
    ]
    # The participant's subject is conversation-scoped, so it is resolved per conversation.
    subjects_by_zinvite = {
        conv.polis_id: participant_subject(participant, conv)
        for conv in submission_conversations if conv.polis_id
    } if participant else {}
    remaining_by_zinvite = {}
    if subjects_by_zinvite:
        result = polis_client.get_statements_remaining_bulk(subjects_by_zinvite)
        if result:
            remaining_by_zinvite = result

    for conv in all_conversations:
        participation = lane.pseudonym_map.get(conv.id)
        lane.signals_map[conv.id] = {
            'phases': active_phases(conv),
            'arguments_done': None,
            'tasks': {},
            'informed_done': None,
            'outputs': output_items(conv, joined=participation is not None),
            'statements_remaining': remaining_by_zinvite.get(conv.polis_id),
            'reveal': reveal_context(conv, participation) if conv.closed_at else None,
            'scheduled_transition': scheduled_transition(conv),
        }

    # The completion of the other two action phases (#519), only where they are open.
    # The informed read is one Polis query per consultation inside the page load: after
    # the first failure the rest are skipped and stay unknown, so an outage costs one
    # short wait, not one per consultation.
    # One moderation read for both phases across the whole lane. Unknown progress
    # stays unknown if Polis cannot tell us which cards are visible.
    zinvites = [conv.polis_id for conv in joined_conversations
                if conv.active and not conv.paused
                and (conv.phase_argument_mapping or conv.phase_informed_voting)]
    hidden = polis_client.get_hidden_statement_ids(zinvites) if zinvites else {}
    blocked = {cid for cid, in db.session.query(ConversationBan.conversation_id).filter_by(
        participant_id=participant.id, lifted_at=None,
    )} if joined_conversations else set()
    polis_failed = False
    for conv in joined_conversations:
        signal = lane.signals_map[conv.id]
        if not participant_can_act(active=conv.active, paused=conv.paused,
                                   phases=signal['phases']):
            continue
        if 'submission' in signal['phases'] and signal['statements_remaining']:
            signal['tasks']['explore'] = signal['statements_remaining']
        if hidden is None:
            continue
        hidden_tids = hidden.get(conv.polis_id, set())
        if 'argument_mapping' in signal['phases']:
            count_tasks = reason_tasks if uses_beta(conv) else argument_tasks
            pending = count_tasks(conv, lane.pseudonym_map[conv.id], hidden_tids=hidden_tids)
            if pending is not None:
                signal['arguments_done'] = not any(pending.values())
                signal['tasks'].update(pending)
        if ('informed_voting' in signal['phases'] and conv.phase6_polis_conversation_id
                and not polis_failed):
            count, polis_failed = _informed_remaining(
                conv, participant_subject(participant, conv), polis_client, hidden_tids)
            if count is not None:
                signal['informed_done'] = count == 0
                signal['tasks']['informed'] = count

    buckets: dict[ConversationBucket, list[Conversation]] = {
        'needs_attention': [], 'caught_up': [], 'inactive': [], 'archived': [],
    }
    for conv in joined_conversations:
        signal = lane.signals_map[conv.id]
        if conv.id in blocked:
            signal['tasks'] = {}
        bucket = classify_joined_conversation(
            active=conv.active,
            paused=conv.paused,
            phases=signal['phases'],
            statements_remaining=signal['statements_remaining'],
            arguments_done=signal['arguments_done'],
            informed_done=signal['informed_done'],
        )
        buckets[bucket].append(conv)
    lane.attention_joined = buckets['needs_attention']
    lane.caught_up_joined = buckets['caught_up']
    lane.inactive_joined = buckets['inactive']
    lane.archived_joined = buckets['archived']
    return lane
