from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

# All DateTime columns store UTC (naive). datetime.now(timezone.utc) is used
# everywhere so values are correct; timezone metadata is not stored at DB level
# because SQLite and MySQL both ignore DateTime(timezone=True).

ACCESS_POLICIES = ('public', 'invite_only', 'demo')
GATING_TYPES   = ('invite_only', 'voucher', 'wiki_based')
ADMIN_ROLES     = ('moderator', 'organizer')   # conversation-scoped; site-wide access is Participant.is_global_admin
SHORT_TITLE_MAX = 40   # characters in a consultation's short title (#688)
ARGUMENT_SIDES  = ('pro', 'con')
FLAG_CONTENT_TYPES = ('statement', 'argument')
FLAG_CATEGORIES = ('personal_attack', 'privacy', 'off_topic', 'other', 'unclear')
FLAG_STATUSES = ('open', 'resolved')
STATEMENT_MODERATION_POLICIES = ('moderate', 'auto_approve')

# This is deliberately a string discriminator rather than a SQL Enum or a check
# constraint. New authentication methods must be able to add a value without a
# table-wide migration over existing participant rows.
ACCOUNT_KIND_WIKIMEDIA = 'wikimedia'
ACCOUNT_KIND_VOUCHER = 'voucher'


class Participant(db.Model):
    __tablename__ = 'participants'

    id               = db.Column(db.Integer, primary_key=True)
    mw_user_id       = db.Column(db.Integer, nullable=True, unique=True)
    mw_username      = db.Column(db.String(255), nullable=True)
    account_kind     = db.Column(db.String(32), nullable=False,
                                 default=ACCOUNT_KIND_WIKIMEDIA,
                                 server_default=ACCOUNT_KIND_WIKIMEDIA)
    # Wikimedia accounts are conversation-independent. Voucher accounts set this
    # to the one conversation they are allowed to enter.
    conversation_id  = db.Column(
        db.Integer,
        db.ForeignKey('conversations.id', ondelete='CASCADE'),
        nullable=True,
    )
    # Stable opaque token passed to Particiapi. Version 1 was sha256(mw_user_id),
    # which is enumerable; version 2 is keyed HMAC and is not recomputable without
    # the deployment secret.
    xid              = db.Column(db.String(64), nullable=False, unique=True)
    xid_key_version  = db.Column(db.Integer, nullable=False, default=2, server_default='2')
    is_demo          = db.Column(db.Boolean, default=False, nullable=False,
                                 server_default=sa.false())
    is_global_admin  = db.Column(db.Boolean, default=False, nullable=False)
    created_at       = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    participations = db.relationship('Participation', back_populates='participant')
    roles          = db.relationship('AdminRole', foreign_keys='AdminRole.participant_id',
                                     back_populates='participant')
    conversation   = db.relationship(
        'Conversation',
        foreign_keys=[conversation_id],
        back_populates='voucher_participants',
    )


class FeaturePreference(db.Model):
    """An account's explicit on/off choice for one optional interface feature (#677)."""
    __tablename__ = 'feature_preferences'

    participant_id = db.Column(
        db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'), primary_key=True,
    )
    feature = db.Column(db.String(64), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False)


class DashboardPreference(db.Model):
    """One site admin's choice to follow or hide a consultation (#664)."""
    __tablename__ = 'dashboard_preferences'

    participant_id = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
                               primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                primary_key=True)
    listing = db.Column(db.String(12), nullable=False)


class Conversation(db.Model):
    __tablename__ = 'conversations'
    __table_args__ = (
        # Invariant: permanently closed conversations must not be active or paused.
        db.CheckConstraint(
            '(closed_at IS NULL) OR (active = 0 AND paused = 0)',
            name='closed_conversation_inactive',
        ),
        # One-to-one: each wiki-polis conversation maps to at most one Phase 6 Polis
        # conversation. The UNIQUE constraint converts a double-init race into a loud
        # IntegrityError rather than a silent overwrite.
        db.UniqueConstraint('phase6_polis_conversation_id',
                            name='uq_conversations_phase6_polis_conversation_id'),
        db.CheckConstraint(
            "statement_moderation_policy IN ('moderate', 'auto_approve')",
            name='ck_conversation_statement_moderation_policy',
        ),
    )

    id           = db.Column(db.Integer, primary_key=True)
    slug         = db.Column(db.String(80), nullable=False, unique=True)
    polis_id     = db.Column(db.String(50), nullable=False, unique=True)  # Polis zinvite
    title        = db.Column(db.String(255), nullable=False)
    # A few words for update mails and reminders (#688), at most SHORT_TITLE_MAX characters;
    # None when the organizer gave none, and then the full title is used
    # (``services.reminders.mail_title``).
    short_title  = db.Column(db.String(SHORT_TITLE_MAX), nullable=True)
    language     = db.Column(db.String(10), nullable=False, default='en')  # BCP 47 tag
    intro_text   = db.Column(db.Text, nullable=True)   # Markdown (#631)
    outro_text   = db.Column(db.Text, nullable=True)   # Markdown (#631)
    active       = db.Column(db.Boolean, default=True, nullable=False)
    paused       = db.Column(db.Boolean, default=False, nullable=False)  # reversible; does NOT start reveal clock
    # ``access_policy`` is retained as a compatibility alias while the access
    # epic moves admission and visibility to these explicit settings. ``demo``
    # remains a separate process kind and is not represented by ``gated``.
    access_policy = db.Column(db.String(20), nullable=False, default='public')
    gated         = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=sa.false())
    gating_type   = db.Column(db.String(32), nullable=True)
    announce      = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=sa.false())
    information   = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=sa.false())
    results_shared = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=sa.false())
    show_usernames = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=sa.false())
    access_request_text = db.Column(db.Text, nullable=True)
    # Aggregate entry counters since deployment (#664). No codes or people.
    code_entries_accepted = db.Column(db.BigInteger, nullable=False, server_default='0')
    code_entries_invalid = db.Column(db.BigInteger, nullable=False, server_default='0')
    # Local default for future participant statements. Nullable only for legacy rows:
    # their current upstream strict_moderation value is adopted on first reconciliation.
    statement_moderation_policy = db.Column(
        db.String(20), nullable=True, default='moderate',
    )
    # Optional join-time AccountEligibility event gate (#146). Empty event id = open
    # to any logged-in user allowed by access_policy.
    eligibility_event_id = db.Column(db.String(80), nullable=True)
    eligibility_label    = db.Column(db.String(255), nullable=True)
    created_at   = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    closed_at    = db.Column(db.DateTime, nullable=True)   # set on permanent close; drives reveal timeline (irreversible)
    phase_route   = db.Column(db.String(32), nullable=False, default='default_7',
                              server_default='default_7')
    recommended_quantities = db.Column(db.JSON, nullable=True, default=dict)
    scheduled_transition_at = db.Column(db.DateTime, nullable=True)
    scheduled_transition_target = db.Column(db.String(32), nullable=True)
    scheduled_transition_frozen = db.Column(db.Boolean, nullable=False, default=False,
                                            server_default=sa.false())
    # Pending one-shot action on the Explore schedule, consumed when it fires (#304).
    scheduled_close_statements = db.Column(db.Boolean, nullable=False, default=False,
                                           server_default=sa.false())
    report_filter_snapshot = db.Column(db.JSON, nullable=True)
    # Reminders (#577): the wiki the bot sends from, and whether a talk-page note
    # names the consultation (it is public, so off by default).
    reminder_wiki = db.Column(db.String(32), nullable=False, default='metawiki',
                              server_default='metawiki')
    reminder_talk_names_consultation = db.Column(db.Boolean, nullable=False, default=False,
                                                 server_default=sa.false())
    # Which channels the organizer allows for this consultation's reminders (owner Q161,
    # Q162): one of REMINDER_CHANNEL_CHOICES. A participant gets a reminder only on the
    # channels they ticked that this allows. A string, not a check constraint.
    reminder_channels = db.Column(db.String(8), nullable=False, default='email',
                                  server_default='email')
    # New statements closed by hand (#304 part a): participants may no longer submit a NEW
    # statement; rewordings and votes stay open, and staff seeding is not affected.
    new_statements_closed = db.Column(db.Boolean, nullable=False, default=False,
                                      server_default=sa.false())

    # Phase toggles — each controls whether that phase is available to participants.
    # Independent, default off; admin sets them via the conversation panel.
    phase_submission       = db.Column(db.Boolean, default=False, nullable=False)
    phase_personal_results = db.Column(db.Boolean, default=False, nullable=False)
    phase_argument_mapping = db.Column(db.Boolean, default=False, nullable=False)
    # Cleanup — a passive phase between argument mapping and informed voting (#163):
    # participants do nothing; the organizer moderates arguments before the second
    # voting round. Default off; set via the guided transition.
    phase_cleanup          = db.Column(db.Boolean, default=False, nullable=False,
                                       server_default=sa.false())
    phase_public_results   = db.Column(db.Boolean, default=False, nullable=False)
    # Phase 6 — informed voting: a second, independent voting round on featured
    # statements only, with arguments shown inline. Enabling this toggle triggers
    # creation of a dedicated Polis conversation (see phase6_polis_conversation_id).
    phase_informed_voting  = db.Column(db.Boolean, default=False, nullable=False,
                                       server_default=sa.false())

    # Phase 6 Polis mapping — nullable until Phase 6 is initialised by the admin.
    # Uniqueness enforced by the table-level constraint above.
    phase6_polis_conversation_id = db.Column(db.String(50), nullable=True)

    # Argument vote method + method-specific config, e.g.:
    #   vote_method='kApproval', vote_data={'k': 2}
    # 'openApproval' is the Arguments beta (#400); see services/arguments_version.py.
    argument_vote_method   = db.Column(db.String(50), nullable=False, default='kApproval')
    argument_vote_data     = db.Column(db.JSON, nullable=False, default=lambda: {'K': 2})

    participations     = db.relationship('Participation', back_populates='conversation')
    voucher_participants = db.relationship(
        'Participant',
        foreign_keys='Participant.conversation_id',
        back_populates='conversation',
    )
    invites            = db.relationship('ConversationInvite', back_populates='conversation',
                                         cascade='all, delete-orphan')
    voucher_batches    = db.relationship('VoucherBatch', back_populates='conversation',
                                         cascade='all, delete-orphan')
    roles              = db.relationship('AdminRole', back_populates='conversation')
    featured_statements = db.relationship('FeaturedStatement', back_populates='conversation',
                                          cascade='all, delete-orphan')


class ConsultationRequest(db.Model):
    __tablename__ = 'consultation_requests'

    id = db.Column(db.Integer, primary_key=True)
    participant_id = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
                               nullable=False, index=True)
    active_for = db.Column(db.Integer, unique=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='SET NULL'))
    title = db.Column(db.String(255), nullable=False)
    purpose = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(16), nullable=False)
    reason = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    participant = db.relationship('Participant')
    conversation = db.relationship('Conversation')


class ConsultationLabel(db.Model):
    """Working notes for the console only. Do not include in public DTOs or exports."""
    __tablename__ = 'consultation_labels'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    # Casefold in Python for the same Unicode semantics on SQLite and MariaDB.
    # Up to three code points per input character. Keep accents distinct.
    name_key = db.Column(db.String(150).with_variant(
        mysql.VARCHAR(150, charset='utf8mb4', collation='utf8mb4_bin'), 'mysql', 'mariadb'),
        nullable=False, unique=True)
    kind = db.Column(db.String(16), nullable=False)
    colour = db.Column(db.String(16), nullable=False)
    description = db.Column(db.String(255), nullable=False, default='')
    created_by = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'))
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class ConversationLabel(db.Model):
    __tablename__ = 'conversation_labels'

    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                primary_key=True)
    label_id = db.Column(db.Integer, db.ForeignKey('consultation_labels.id', ondelete='CASCADE'),
                         primary_key=True)


class ConsultationCounts(db.Model):
    """Last refresh attempt. All totals are null while in progress or unavailable."""
    __tablename__ = 'consultation_counts'

    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                primary_key=True)
    generation = db.Column(db.Integer, nullable=False, server_default='0')
    participants = db.Column(db.Integer)
    statements = db.Column(db.Integer)
    responses = db.Column(db.Integer)
    taken_at = db.Column(db.DateTime)  # Null until scheduled refresh begins.


class Participation(db.Model):
    __tablename__  = 'participations'
    __table_args__ = (db.UniqueConstraint('participant_id', 'conversation_id'),
                      db.UniqueConstraint('pseudonym'),
                      db.CheckConstraint('pseudonym = LOWER(pseudonym)', name='pseudonym_lowercase'))

    id              = db.Column(db.Integer, primary_key=True)
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='RESTRICT'), nullable=False)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    pseudonym       = db.Column(db.String(80), nullable=False)  # unique across all participations; never deleted
    accepted_at     = db.Column(db.DateTime, nullable=False,
                                default=lambda: datetime.now(timezone.utc))
    # DEPRECATED (#576 part b): the two join ticks. The application no longer reads or
    # writes these; a person's reminder choices live in ReminderOptIn, per channel and
    # message type. They still hold what they held at the upgrade, so a rollback of the
    # code must run the migration's downgrade first (it writes the choices back). Dropped
    # in a later migration once the reminder_optins table is proven in production.
    notify_email      = db.Column(db.Boolean, default=False, nullable=False)
    notify_talk_page  = db.Column(db.Boolean, default=False, nullable=False)
    # Opt-in identity reveal: set once by participant, irreversible during reveal window.
    # Stored here (not derived from Participant) so older exports remain valid.
    # Nullified automatically 60 days after conversation close (data minimisation).
    public_username   = db.Column(db.String(255), nullable=True)
    revealed_at       = db.Column(db.DateTime, nullable=True)
    # Polis statement IDs of entirely new statements submitted by this participant.
    # Quota = len(new_stmt_ids). Slots consumed at submit time; never returned.
    new_stmt_ids      = db.Column(db.JSON, nullable=False, default=list)
    last_engagement   = db.Column(db.DateTime, nullable=True)
    # Phase 6 card display order: list of FeaturedStatement IDs in the order shown to
    # this participant. Set once on first visit to the informed-voting tab; stable across
    # reloads. Same pattern as ArgumentSideState.argument_order.
    phase6_card_order = db.Column(db.JSON, nullable=True)
    # DEPRECATED (#406): the old join-time eligibility copy (#146). The application no
    # longer reads or writes these; the verdict lives in EligibilityVerdict. Kept so the
    # values on existing rows survive; dropped in a later migration once the
    # eligibility_verdicts table is proven in production.
    eligibility_status     = db.Column(db.String(16), nullable=True)
    eligibility_checked_at = db.Column(db.DateTime, nullable=True)
    eligibility_detail     = db.Column(db.JSON, nullable=True)
    # Join consent record (#517): when the participant ticked the join page's consent box
    # (which also grants the CC0 licence), and to which wording: '<message key>@<first 8
    # hex of the sha256 of the English text>'. NULL on rows from before #517. A demo
    # auto-join stays NULL until the tick asked in the practice conversation (#518).
    consent_at             = db.Column(db.DateTime, nullable=True)
    consent_version        = db.Column(db.String(80), nullable=True)

    participant  = db.relationship('Participant', back_populates='participations')
    conversation = db.relationship('Conversation', back_populates='participations')


class EligibilityVerdict(db.Model):
    """canivote's last answer for one account and one eligibility policy (#406).

    One row per participant and policy, shared by every consultation that uses the policy.
    It holds the verdict and which rules were not met or could not be measured, each as
    its position in canivote's ``criteria`` list and its metric id; never the observed
    values, canivote's prose, or the username. A failed call never overwrites a verdict:
    it only moves ``attempted_at`` and ``retry_at``. ``verdict`` is NULL while no call has
    answered yet. A ``not_eligible`` row with no failed and no unmeasured rules is
    canivote's "no such account".
    """
    __tablename__ = 'eligibility_verdicts'
    __table_args__ = (
        sa.UniqueConstraint('participant_id', 'policy_id',
                            name='uq_eligibility_verdicts_participant_policy'),
        sa.Index('ix_eligibility_verdicts_attempted_at', 'attempted_at'),
    )

    id               = db.Column(db.Integer, primary_key=True)
    participant_id   = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
                                 nullable=False)
    policy_id        = db.Column(db.String(80), nullable=False)
    verdict          = db.Column(db.String(16), nullable=True)  # eligible|not_eligible|indeterminate
    failed_rules     = db.Column(db.JSON, nullable=False, default=list)      # [{'index', 'metric'}]
    unmeasured_rules = db.Column(db.JSON, nullable=False, default=list)      # [{'index', 'metric'}]
    checked_at       = db.Column(db.DateTime, nullable=True)   # when ``verdict`` was answered
    attempted_at     = db.Column(db.DateTime, nullable=False)  # the last call, answered or not
    retry_at         = db.Column(db.DateTime, nullable=True)   # no call before this, after a failure


class ConversationBan(db.Model):
    __tablename__ = 'conversation_bans'

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'), nullable=False)
    banned_by_id    = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)
    summary         = db.Column(db.Text, nullable=True)
    created_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    lifted_at       = db.Column(db.DateTime, nullable=True)
    lifted_by_id    = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)
    lift_summary    = db.Column(db.Text, nullable=True)

    conversation = db.relationship('Conversation')
    participant  = db.relationship('Participant', foreign_keys=[participant_id])
    banned_by    = db.relationship('Participant', foreign_keys=[banned_by_id])
    lifted_by    = db.relationship('Participant', foreign_keys=[lifted_by_id])


class ContentFlag(db.Model):
    __tablename__ = 'content_flags'
    __table_args__ = (
        db.CheckConstraint(
            "((content_type = 'statement' AND statement_tid IS NOT NULL AND argument_id IS NULL) "
            "OR (content_type = 'argument' AND argument_id IS NOT NULL AND statement_tid IS NULL))",
            name='content_flag_target_check',
        ),
    )

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)
    content_type    = db.Column(db.Enum(*FLAG_CONTENT_TYPES, name='flag_content_type'), nullable=False)
    statement_tid   = db.Column(db.Integer, nullable=True)
    argument_id     = db.Column(db.Integer, db.ForeignKey('arguments.id', ondelete='CASCADE'), nullable=True)
    category        = db.Column(db.Enum(*FLAG_CATEGORIES, name='flag_category'), nullable=False)
    detail          = db.Column(db.Text, nullable=True)
    status          = db.Column(db.Enum(*FLAG_STATUSES, name='flag_status'), nullable=False, default='open')
    created_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    resolved_at     = db.Column(db.DateTime, nullable=True)
    resolved_by_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)
    resolution_note = db.Column(db.Text, nullable=True)

    conversation = db.relationship('Conversation')
    participant  = db.relationship('Participant', foreign_keys=[participant_id])
    argument     = db.relationship('Argument')
    resolved_by  = db.relationship('Participant', foreign_keys=[resolved_by_id])


class ConversationInvite(db.Model):
    __tablename__  = 'conversation_invites'
    __table_args__ = (db.UniqueConstraint('conversation_id', 'mw_username'),)

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    mw_username     = db.Column(db.String(255), nullable=False)
    mw_user_id      = db.Column(db.Integer, nullable=True)
    invited_by      = db.Column(db.String(255), nullable=True)
    created_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    conversation = db.relationship('Conversation', back_populates='invites')


class CommandReceipt(db.Model):
    """Durable idempotency record for non-idempotent browser commands.

    A pending row blocks blind retries when an upstream POST may have succeeded
    without a response. Completed rows replay the original privacy-safe result.
    """
    __tablename__ = 'command_receipts'
    __table_args__ = (
        db.UniqueConstraint(
            'participant_id', 'conversation_id', 'command', 'idempotency_key',
            name='uq_command_receipt_scope_key',
        ),
        db.CheckConstraint(
            "(state = 'pending' AND response IS NULL AND completed_at IS NULL) "
            "OR (state = 'completed' AND response IS NOT NULL "
            "AND completed_at IS NOT NULL)",
            name='ck_command_receipt_lifecycle',
        ),
        db.Index('ix_command_receipts_created_at', 'created_at'),
    )

    id = db.Column(db.Integer, primary_key=True)
    participant_id = db.Column(
        db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
        nullable=False,
    )
    conversation_id = db.Column(
        db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
        nullable=False,
    )
    command = db.Column(db.String(64), nullable=False)
    idempotency_key = db.Column(db.String(128), nullable=False)
    request_hash = db.Column(db.String(64), nullable=False)
    state = db.Column(db.String(16), nullable=False, default='pending')
    response = db.Column(db.JSON, nullable=True)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
    )
    completed_at = db.Column(db.DateTime, nullable=True)


class StatementPassSignal(db.Model):
    """Optional participant reason attached to a Polis pass vote (#287)."""
    __tablename__ = 'statement_pass_signals'
    __table_args__ = (
        db.UniqueConstraint(
            'participant_id', 'conversation_id', 'statement_id',
            name='uq_statement_pass_signal_target',
        ),
        db.CheckConstraint(
            "reason IN ('unsure', 'confusing')",
            name='ck_statement_pass_signal_reason',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    participant_id = db.Column(
        db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
        nullable=False,
    )
    conversation_id = db.Column(
        db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
        nullable=False,
    )
    statement_id = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(16), nullable=False)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
    )
    updated_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AdminRole(db.Model):
    __tablename__  = 'admin_roles'
    __table_args__ = (db.UniqueConstraint('participant_id', 'conversation_id', 'role'),)

    id              = db.Column(db.Integer, primary_key=True)
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'), nullable=False)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    role            = db.Column(db.Enum(*ADMIN_ROLES, name='admin_role_type'), nullable=False)
    granted_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    granted_by      = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)

    participant  = db.relationship('Participant', foreign_keys=[participant_id],
                                   back_populates='roles')
    conversation = db.relationship('Conversation', back_populates='roles')


class FeaturedStatement(db.Model):
    __tablename__  = 'featured_statements'
    __table_args__ = (
        db.UniqueConstraint('conversation_id', 'polis_statement_id'),
        # Phase 6: each featured statement maps to at most one Polis statement in the
        # Phase 6 conversation. NULL values are excluded from the uniqueness check by
        # SQL semantics (NULL != NULL), so un-seeded rows do not conflict.
        db.UniqueConstraint('conversation_id', 'phase6_polis_statement_id',
                            name='uq_featured_statements_phase6_polis_statement_id'),
    )

    id                  = db.Column(db.Integer, primary_key=True)
    conversation_id     = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    polis_statement_id  = db.Column(db.Integer, nullable=False)
    statement_text      = db.Column(db.Text, nullable=True)  # cached from Particiapi; used when API is unavailable
    suggested_by_system = db.Column(db.Boolean, default=False, nullable=False)
    confirmed_by_admin  = db.Column(db.Boolean, default=False, nullable=False)
    created_at          = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # Phase 6 mapping: Polis statement ID within the Phase 6 conversation.
    # Null until Phase 6 is initialised. Links to polis_statement_id via our record.
    phase6_polis_statement_id = db.Column(db.Integer, nullable=True)
    conversation = db.relationship('Conversation', back_populates='featured_statements')
    arguments    = db.relationship('Argument', back_populates='featured_statement',
                                   cascade='all, delete-orphan')


class StatementRevision(db.Model):
    """One correction of a statement's text (#600): who, when, before, after. It belongs
    to the statement (conversation and statement id), not to a featured selection, so it
    outlives removing and re-selecting one (owner, 2026-12-20). Only the app's copy is
    corrected; the round-1 text in the voting service never is."""
    __tablename__ = 'statement_revisions'
    __table_args__ = (
        db.Index('ix_statement_revisions_statement', 'conversation_id', 'polis_statement_id'),
    )

    id                    = db.Column(db.Integer, primary_key=True)
    conversation_id       = db.Column(db.Integer,
                                      db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                      nullable=False)
    polis_statement_id    = db.Column(db.Integer, nullable=False)
    old_text              = db.Column(db.Text, nullable=False)
    new_text              = db.Column(db.Text, nullable=False)
    actor_participant_id  = db.Column(db.Integer,
                                      db.ForeignKey('participants.id', ondelete='SET NULL'),
                                      nullable=True)
    created_at            = db.Column(db.DateTime, nullable=False,
                                      default=lambda: datetime.now(timezone.utc))


class Argument(db.Model):
    __tablename__  = 'arguments'
    __table_args__ = (
        # Enforces one argument per side per pseudonym per featured statement.
        # NULL proposer_pseudonym (seeded arguments) is exempt — SQL NULL != NULL.
        db.UniqueConstraint('featured_statement_id', 'proposer_pseudonym', 'side',
                            name='uq_arguments_featured_pseudonym_side'),
    )

    id                    = db.Column(db.Integer, primary_key=True)
    featured_statement_id = db.Column(db.Integer, db.ForeignKey('featured_statements.id', ondelete='CASCADE'),
                                      nullable=False)
    proposer_pseudonym    = db.Column(db.String(80), nullable=True)
    body                  = db.Column(db.String(1000), nullable=False)  # 280 characters as displayed; 1000 code points cap (#616)
    side                  = db.Column(db.Enum(*ARGUMENT_SIDES, name='argument_side'), nullable=False)
    hidden                = db.Column(db.Boolean, nullable=False, default=False)
    created_at            = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    featured_statement = db.relationship('FeaturedStatement', back_populates='arguments')
    votes              = db.relationship('ArgumentVote', back_populates='argument',
                                         cascade='all, delete-orphan')


class ArgumentVote(db.Model):
    __tablename__  = 'argument_votes'
    __table_args__ = (db.UniqueConstraint('argument_id', 'participant_id'),)

    id             = db.Column(db.Integer, primary_key=True)
    argument_id    = db.Column(db.Integer, db.ForeignKey('arguments.id', ondelete='CASCADE'), nullable=False)
    participant_id = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'), nullable=False)
    # Interpretation depends on conversation.argument_vote_method:
    #   kApproval, openApproval → value is null (row presence = approval or tick)
    #   ranking   → value is the rank position (1 = highest)
    value          = db.Column(db.Integer, nullable=True)
    created_at     = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    argument    = db.relationship('Argument', back_populates='votes')
    voter       = db.relationship('Participant')


class ArgumentSideState(db.Model):
    """Per-participant per-featured-statement per-side state.

    Created on first view of a side. Stores the randomised display order
    (list of argument IDs) so each participant sees a stable personal order
    that is independent of insertion order. Also records whether the
    participant explicitly skipped proposing on this side (gate tracking).
    """
    __tablename__  = 'argument_side_states'
    __table_args__ = (db.UniqueConstraint('participant_id', 'featured_statement_id', 'side'),)

    id                    = db.Column(db.Integer, primary_key=True)
    participant_id        = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'), nullable=False)
    featured_statement_id = db.Column(db.Integer, db.ForeignKey('featured_statements.id', ondelete='CASCADE'),
                                      nullable=False)
    side                  = db.Column(db.Enum(*ARGUMENT_SIDES, name='argument_side_state_side'),
                                      nullable=False)
    # Ordered list of argument IDs as shown to this participant.
    # New arguments appended at a random position when first encountered.
    argument_order        = db.Column(db.JSON, nullable=False, default=list)
    skipped               = db.Column(db.Boolean, nullable=False, default=False)
    created_at            = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    participant        = db.relationship('Participant')
    featured_statement = db.relationship('FeaturedStatement')


class AuditEvent(db.Model):
    """Append-only accountability record (#135) for admin/moderation write actions
    and Explore order and pack events (#506, #505). NEVER updated. Holds ids / enums /
    counts only — never statement text, vote content, usernames, xid, or any PII
    (the writer's contract, see record_audit).

    FKs use ON DELETE SET NULL (not CASCADE): the trail must outlive a deleted participant
    or conversation — governance durability.
    """
    __tablename__ = 'audit_events'

    id                   = db.Column(db.Integer, primary_key=True)
    ts                   = db.Column(db.DateTime, nullable=False,
                                     default=lambda: datetime.now(timezone.utc))
    actor_participant_id = db.Column(db.Integer,
                                     db.ForeignKey('participants.id', ondelete='SET NULL'),
                                     nullable=True)
    conversation_id      = db.Column(db.Integer,
                                     db.ForeignKey('conversations.id', ondelete='SET NULL'),
                                     nullable=True)
    operation            = db.Column(db.String(64), nullable=False)
    target_type          = db.Column(db.String(32), nullable=True)
    target_id            = db.Column(db.String(64), nullable=True)
    outcome              = db.Column(db.String(16), nullable=False, default='ok')
    detail               = db.Column(db.JSON, nullable=False, default=dict)

    __table_args__ = (
        db.Index('ix_audit_events_conv_ts', 'conversation_id', 'ts'),
        db.Index('ix_audit_events_actor_ts', 'actor_participant_id', 'ts'),
    )


class StatementProvenance(db.Model):
    """Records that a statement is a *derivative* of an existing one (#143).

    wiki-polis has no general statement table — statements live in Polis (`comments`),
    keyed by a Polis statement id (`tid`). So provenance lives here, keyed by
    (conversation_id, polis_statement_id of the NEW statement). Absence of a row = `new`
    (the default); a row exists only for derivatives.

    `derived_from_tid` is a parent pointer, so derivatives form a chain/tree that the
    clustering/weighting consumers resolve into lineage groups (see _lineage_group).

    Similarity-at-creation scores live in the related StatementSimilarityScore rows — one
    per metric (e.g. a cheap 'char' fallback now, a 'semantic' model from #207 later), so a
    link can carry several kinds of score without a schema change.
    """
    __tablename__ = 'statement_provenance'

    id                 = db.Column(db.Integer, primary_key=True)
    conversation_id    = db.Column(db.Integer,
                                   db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                   nullable=False)
    polis_statement_id = db.Column(db.Integer, nullable=False)   # the NEW (derivative) tid
    derived_from_tid   = db.Column(db.Integer, nullable=False)   # the parent it improves on
    provenance_type    = db.Column(db.String(16), nullable=False, default='derivative')  # new|derivative
    link_method        = db.Column(db.String(16), nullable=False, default='declared')    # declared|detected
    created_at         = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    scores = db.relationship('StatementSimilarityScore', back_populates='provenance',
                             cascade='all, delete-orphan')

    __table_args__ = (
        # The composite unique also serves conversation_id-only lookups (leading column),
        # so no standalone conversation_id index is needed.
        db.UniqueConstraint('conversation_id', 'polis_statement_id',
                            name='uq_statement_provenance_conv_tid'),
    )


class StatementSimilarityScore(db.Model):
    """One similarity-at-creation score for a provenance link (#143/#207).

    Several kinds coexist — a cheap always-available `char` fallback and a `semantic`
    model score (#207) — so consumers can prefer semantic when present and fall back to
    char. `model` names the scorer/version; `value` is a similarity in [0, 1], **higher =
    more similar** (cosine similarity is the standard metric). Unique per (provenance,
    model) so re-scoring a metric replaces rather than duplicates.
    """
    __tablename__ = 'statement_similarity_scores'

    id            = db.Column(db.Integer, primary_key=True)
    provenance_id = db.Column(db.Integer,
                              db.ForeignKey('statement_provenance.id', ondelete='CASCADE'),
                              nullable=False)
    model         = db.Column(db.String(64), nullable=False)   # scorer name/version, e.g. 'char', 'semantic-v1'
    value         = db.Column(db.Float, nullable=False)        # similarity, higher = more similar
    scored_at     = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    provenance = db.relationship('StatementProvenance', back_populates='scores')

    __table_args__ = (
        db.UniqueConstraint('provenance_id', 'model', name='uq_similarity_score_prov_model'),
    )


class CopiedStatement(db.Model):
    """Where a statement of a duplicated consultation came from (#408).

    Duplicating a consultation can re-create some of the source's statements in the copy's
    own Polis conversation. Every one of them is posted there as a seed statement by the
    system account, so Polis alone no longer says who wrote the original. This row keeps
    that provenance: one per copied statement, written when the copy is made, never shown.

    Ids only, never statement text or the author's name: ``source_conversation_id`` and
    ``source_statement_id`` (the original's tid) point at the original, and
    ``by_participant`` says whether a participant wrote it (true) or the source's
    organizers or system account did (a seed statement, false). ``source_conversation_id``
    is a plain id, not a foreign key, so the record outlives a deleted source.
    """
    __tablename__ = 'copied_statements'

    id                     = db.Column(db.Integer, primary_key=True)
    conversation_id        = db.Column(db.Integer,
                                       db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                       nullable=False)
    polis_statement_id     = db.Column(db.Integer, nullable=True)   # the copy's tid; None if Polis gave none
    source_conversation_id = db.Column(db.Integer, nullable=False)
    source_statement_id    = db.Column(db.Integer, nullable=False)  # the original's tid
    by_participant         = db.Column(db.Boolean, nullable=False)
    created_at             = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        # Leading conversation_id also serves the foreign key's lookups.
        db.UniqueConstraint('conversation_id', 'source_statement_id',
                            name='uq_copied_statements_conv_source_tid'),
    )


class RecognitionLink(db.Model):
    """Revocable consent for one selection, tied to the exact preview (#486)."""
    __tablename__ = 'recognition_links'
    participation_id = db.Column(db.Integer, db.ForeignKey('participations.id', ondelete='CASCADE'),
                                 primary_key=True)
    selection_id = db.Column(db.Integer, db.ForeignKey('featured_statements.id', ondelete='CASCADE'),
                             primary_key=True)
    token = db.Column(db.String(48), nullable=False, unique=True)
    preview = db.Column(db.String(64), nullable=False)
    participation = db.relationship('Participation')


class PublishedReport(db.Model):
    """One version of the published final report (#759).

    One row is written when the report is published, and one more each time a site admin
    regenerates it. The newest row is the published report: the report page is served from
    it, not computed again, so moderation after publication no longer changes what readers
    see or quote. Every reader can open earlier versions (#766), with the organizers'
    copy reserved for organizers and site admins, until a site admin withdraws one.

    Two copies of the report payload (the API's ``ResultsReport``), each built for a reader
    who did not join: ``full_payload`` as an organizer reads it (exact counts, groups,
    arguments, the per-group meta table), ``public_payload`` as the public reads it. A
    reader's own answers are never stored: they are added per request. Aggregates and the
    texts the report shows anyway, never a name, vote or pid.
    """
    __tablename__ = 'published_reports'

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer,
                                db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                nullable=False)   # MariaDB indexes a foreign key itself
    full_payload    = db.Column(db.JSON, nullable=False)
    public_payload  = db.Column(db.JSON, nullable=False)
    # When this version was built: at publication, or at a regeneration.
    built_at        = db.Column(db.DateTime, nullable=False,
                                default=lambda: datetime.now(timezone.utc))
    # Set on a version a site admin's regeneration built; None on the one built at publication.
    regenerated_at  = db.Column(db.DateTime, nullable=True)
    # Queue order only. Retrying a PDF must never redate the snapshot.
    pdf_last_attempt_at = db.Column(db.DateTime, nullable=True)
    # Set when a site admin withdrew this earlier version: only site admins can read it.
    withdrawn_at    = db.Column(db.DateTime, nullable=True)


class PublishedReportPDF(db.Model):
    """Immutable public download (#766). Separate so report reads never fetch the file."""
    __tablename__ = 'published_report_pdfs'

    report_id = db.Column(db.Integer, db.ForeignKey('published_reports.id', ondelete='CASCADE'),
                          primary_key=True, autoincrement=False)
    content = db.Column(db.LargeBinary().with_variant(
        mysql.MEDIUMBLOB(), 'mysql', 'mariadb'), nullable=False)


# ── Vouchers (#368) ───────────────────────────────────────────────────────────

# unused -> redeemed (claimed atomically, then resumes its account) -> revoked.
# Nothing sets 'reserved' yet: it is kept for a reserve-until-joined step (#368),
# and a reservation whose reserved_until has passed counts as unused.
VOUCHER_STATUSES = ('unused', 'reserved', 'redeemed', 'revoked')


class VoucherBatch(db.Model):
    __tablename__ = 'voucher_batches'

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    label           = db.Column(db.String(255), nullable=True)
    created_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # From this moment a link (?v=<code>) no longer signs a returning holder back in;
    # the code must be typed (#412). NULL: links resume for as long as the code lives.
    link_resume_until = db.Column(db.DateTime, nullable=True)

    conversation = db.relationship('Conversation', back_populates='voucher_batches')
    vouchers     = db.relationship('VoucherCode', back_populates='batch', cascade='all, delete-orphan')


class VoucherCode(db.Model):
    __tablename__ = 'voucher_codes'
    __table_args__ = (
        # Global uniqueness forces every code to be unique across all batches.
        # An organizer re-using the same raw code in two processes still produces
        # two distinct rows because the HMAC is scoped by conversation_id.
        db.UniqueConstraint('code_hmac', name='uq_voucher_codes_code_hmac'),
        # One code per voucher account: the access check reads the code by its
        # participant, so a second row pointing at the same account is never valid.
        db.UniqueConstraint('participant_id', name='uq_voucher_codes_participant_id'),
        db.CheckConstraint(
            "status IN ('unused', 'reserved', 'redeemed', 'revoked')",
            name='ck_voucher_codes_status',
        ),
    )

    id              = db.Column(db.Integer, primary_key=True)
    batch_id        = db.Column(db.Integer, db.ForeignKey('voucher_batches.id', ondelete='CASCADE'), nullable=False)
    code_hmac       = db.Column(db.String(64), nullable=False)
    status          = db.Column(db.String(16), nullable=False, default='unused',
                                server_default='unused')
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'), nullable=True)
    reserved_until  = db.Column(db.DateTime, nullable=True)
    redeemed_at     = db.Column(db.DateTime, nullable=True)
    revoked_at      = db.Column(db.DateTime, nullable=True)
    expires_at      = db.Column(db.DateTime, nullable=True)
    created_at      = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    batch       = db.relationship('VoucherBatch', back_populates='vouchers')
    participant = db.relationship('Participant')


# ── Reminders (#577) ──────────────────────────────────────────────────────────
# A reminder is one send action: a message type for one consultation on one send
# day (UTC), recorded before anyone is picked. Its deliveries are one row per
# participation and channel, with no username and no message text. Totals are
# counts over the deliveries. Under the retention rule a delivery is unlinked from
# the person (participation and timestamps cleared) and kept, so totals stay.
REMINDER_CHANNELS = ('email', 'talk')
REMINDER_DELIVERY_STATUSES = (
    'pending', 'sent', 'dry_run', 'combined', 'skipped_expired', 'skipped_optout',
    'not_sent_limit', 'failed', 'delayed_not_emailable',
)
# A wiki-mail held back one day because the account could not receive it (#579). It is
# not a failure: it has no reason, and the next day's run tries it once more.
REMINDER_DELAYED_NOT_EMAILABLE = 'delayed_not_emailable'
# How the one talk-page note of #579 ended (reminder_mail_states.note_status).
REMINDER_NOTE_STATUSES = ('sent', 'dry_run', 'failed')
# Every reason the bot client (services/wiki_bot.py) can raise is one of these.
REMINDER_FAILURE_REASONS = (
    'not_emailable', 'refused', 'nobots', 'throttled', 'blocked', 'lagged', 'outcome_unknown',
    'api_error',
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Reminder(db.Model):
    # One reminder per moment: the same type and phase for one consultation on one
    # day is sent once (owner, 2026-10-31). A super admin's staff run is a moment of its
    # own, beside the participant reminder (``staff_run``, owner 2026-12-10).
    __tablename__ = 'reminders'
    __table_args__ = (
        db.UniqueConstraint('conversation_id', 'reminder_type', 'phase_key', 'send_day',
                            'staff_run', name='uq_reminder_moment'),
    )

    id              = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversations.id', ondelete='CASCADE'),
                                nullable=False)
    # A string, not a check constraint, so a new type needs no migration.
    reminder_type   = db.Column(db.String(32), nullable=False)
    # The phase the reminder is about (opened, closing soon); '' for the final message,
    # not NULL, so the one-per-moment key covers it too.
    phase_key       = db.Column(db.String(32), nullable=False, default='', server_default='')
    send_day        = db.Column(db.Date, nullable=False)
    created_by_id   = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'),
                                nullable=True)
    created_at      = db.Column(db.DateTime, nullable=False,
                                default=lambda: datetime.now(timezone.utc))
    # A super admin's trigger on a wiki where the bot is not approved (#576).
    triggered_by_id = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='SET NULL'),
                                nullable=True)
    triggered_at    = db.Column(db.DateTime, nullable=True)
    # Set when the batch recorded this reminder's deliveries; a recorded reminder is
    # never recorded again, even after its rows were unlinked from their people.
    recorded_at     = db.Column(db.DateTime, nullable=True)
    # A super admin's staff-only run (#576), dry or real. It does not count as that
    # day's participant reminder (owner, 2026-12-10): the scheduled run, a trigger by
    # hand and the queue's list leave it alone, and only the staff run hands it out.
    staff_run       = db.Column(db.Boolean, nullable=False, default=False,
                                server_default=sa.false())

    conversation = db.relationship('Conversation')
    deliveries   = db.relationship('ReminderDelivery', back_populates='reminder',
                                   cascade='all, delete-orphan', passive_deletes=True)


class ReminderWikiApproval(db.Model):
    """The site admin confirms one particular reviewed bot approval (#725)."""
    __tablename__ = 'reminder_wiki_approvals'

    wiki = db.Column(db.String(64), primary_key=True)
    reference = db.Column(db.String(512), nullable=False)


class ReminderMailSlot(db.Model):
    """Anonymous live-mail reservations. No link to a person or delivery (#589)."""
    __tablename__ = 'reminder_mail_slots'

    id = db.Column(db.Integer, primary_key=True)
    expires_at = db.Column(db.DateTime, nullable=False)


class ReminderDelivery(db.Model):
    __tablename__ = 'reminder_deliveries'
    __table_args__ = (
        db.UniqueConstraint('reminder_id', 'participation_id', 'channel',
                            name='uq_reminder_delivery_target'),
        db.CheckConstraint(_in_list('channel', REMINDER_CHANNELS),
                           name='ck_reminder_delivery_channel'),
        db.CheckConstraint(_in_list('status', REMINDER_DELIVERY_STATUSES),
                           name='ck_reminder_delivery_status'),
        db.CheckConstraint(
            f"(status = 'failed' AND reason IS NOT NULL AND {_in_list('reason', REMINDER_FAILURE_REASONS)}) "
            "OR (status <> 'failed' AND reason IS NULL)",
            name='ck_reminder_delivery_reason',
        ),
        # The wiki's own error code is kept only on a failure.
        db.CheckConstraint("error_code IS NULL OR status = 'failed'",
                           name='ck_reminder_delivery_error_code'),
    )

    id               = db.Column(db.Integer, primary_key=True)
    reminder_id      = db.Column(db.Integer, db.ForeignKey('reminders.id', ondelete='CASCADE'),
                                 nullable=False)
    # Cleared when the row is unlinked from the person (retention, or the
    # participation removed); the row stays for the totals.
    participation_id = db.Column(db.Integer,
                                 db.ForeignKey('participations.id', ondelete='SET NULL'),
                                 nullable=True)
    channel          = db.Column(db.String(8), nullable=False)
    status           = db.Column(db.String(32), nullable=False, default='pending',
                                 server_default='pending')
    reason           = db.Column(db.String(16), nullable=True)
    error_code       = db.Column(db.String(64), nullable=True)   # the wiki's code, for api_error
    sent_via         = db.Column(db.String(32), nullable=True)   # the wiki that sent it
    claimed_at       = db.Column(db.DateTime, nullable=True)
    attempted_at     = db.Column(db.DateTime, nullable=True)

    reminder      = db.relationship('Reminder', back_populates='deliveries')
    participation = db.relationship('Participation')


class ReminderOptIn(db.Model):
    """One reminder a person asked for (#576 part b): a row means "send me this message
    type on this channel for this consultation"; no row means no.

    The join ticks create the rows, and the person changes them on their reminder
    settings page. Nothing else is stored: not who changed it or when, and not whether a
    talk-page note names the consultation (that is the organizer's setting, read when a
    note is sent).
    """
    __tablename__ = 'reminder_optins'
    __table_args__ = (
        db.UniqueConstraint('participation_id', 'channel', 'reminder_type',
                            name='uq_reminder_optin'),
        db.CheckConstraint(_in_list('channel', REMINDER_CHANNELS),
                           name='ck_reminder_optin_channel'),
    )

    id               = db.Column(db.Integer, primary_key=True)
    participation_id = db.Column(db.Integer,
                                 db.ForeignKey('participations.id', ondelete='CASCADE'),
                                 nullable=False)
    channel          = db.Column(db.String(8), nullable=False)
    # A string, not a check constraint, so a new type needs no migration (as Reminder).
    reminder_type    = db.Column(db.String(32), nullable=False)


class ReminderMailState(db.Model):
    """A person whose account could not receive wiki-mail (#579): the one talk-page note
    they got about it, and whether wiki-mail is paused for them.

    A row is written, and committed, just before the note is posted, and it is never
    removed: one row per person is what keeps the note to one, ever. ``note_status`` is
    empty while the note is being posted. ``paused_at`` is set on a second miss on a
    later day; while it is set the person gets no wiki-mail from any consultation.
    Clearing ``paused_at`` (and nothing else) ends the pause.

    Per person, not per consultation, and never unlinked: the row names no consultation
    and holds no username and no message text. Nothing shows it to organizers or admins.
    """
    __tablename__ = 'reminder_mail_states'
    __table_args__ = (
        db.UniqueConstraint('participant_id', name='uq_reminder_mail_state_participant'),
        db.CheckConstraint(
            f"(note_status IS NULL AND note_reason IS NULL) "
            f"OR (note_status = 'failed' AND note_reason IS NOT NULL "
            f"AND {_in_list('note_reason', REMINDER_FAILURE_REASONS)}) "
            f"OR (note_status IN ('sent', 'dry_run') AND note_reason IS NULL)",
            name='ck_reminder_mail_state_note',
        ),
    )

    id              = db.Column(db.Integer, primary_key=True)
    participant_id  = db.Column(db.Integer, db.ForeignKey('participants.id', ondelete='CASCADE'),
                                nullable=False)
    # The first miss: when the note was claimed, and the wiki whose talk page it went to
    # (the note counts as that day's talk-page message there).
    note_claimed_at = db.Column(db.DateTime, nullable=False)
    note_wiki       = db.Column(db.String(32), nullable=False)
    note_status     = db.Column(db.String(16), nullable=True)
    note_reason     = db.Column(db.String(16), nullable=True)
    paused_at       = db.Column(db.DateTime, nullable=True)


# ── Explicit indexes ──────────────────────────────────────────────────────────
db.Index('ix_participations_participant_id', Participation.participant_id)
db.Index('ix_participations_conversation_id', Participation.conversation_id)
db.Index('ix_conversation_bans_conversation_participant',
         ConversationBan.conversation_id, ConversationBan.participant_id)
db.Index('ix_content_flags_conversation_status',
         ContentFlag.conversation_id, ContentFlag.status, ContentFlag.created_at)
db.Index('ix_content_flags_argument_id', ContentFlag.argument_id)
db.Index('ix_content_flags_statement_tid', ContentFlag.conversation_id, ContentFlag.statement_tid)
db.Index('ix_arguments_featured_statement_id', Argument.featured_statement_id)
db.Index('ix_arguments_proposer_pseudonym', Argument.proposer_pseudonym)
db.Index('ix_argument_votes_argument_id', ArgumentVote.argument_id)
db.Index('ix_argument_votes_participant_id', ArgumentVote.participant_id)
db.Index('ix_argument_side_states_participant_id', ArgumentSideState.participant_id)
db.Index('ix_argument_side_states_featured_statement_id', ArgumentSideState.featured_statement_id)
db.Index('ix_featured_statements_conversation_id', FeaturedStatement.conversation_id)
db.Index('ix_featured_statements_phase6_polis_statement_id',
         FeaturedStatement.conversation_id, FeaturedStatement.phase6_polis_statement_id)
db.Index('ix_voucher_codes_batch_id', VoucherCode.batch_id)
db.Index('ix_voucher_codes_status', VoucherCode.status)
db.Index('ix_voucher_batches_conversation_id', VoucherBatch.conversation_id)
db.Index('ix_reminders_conversation_id', Reminder.conversation_id)
db.Index('ix_reminders_send_day', Reminder.send_day)
db.Index('ix_reminder_deliveries_status', ReminderDelivery.status)
db.Index('ix_reminder_deliveries_participation_id', ReminderDelivery.participation_id)
