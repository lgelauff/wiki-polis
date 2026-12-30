import {ApiContractError} from '../api/client';
import type {components} from '../api/schema';
import type {Message} from './messages';

/** Rule 6 of `plan_i18n.md`: a UI label is never shipped from the server as English.
 *
 *  Several API reads still send both a stable identifier and a display label — the label
 *  predates the catalogue. The identifier is the translatable one, so map it here and
 *  ignore the label. Until those fields are dropped from the contract they stay available
 *  as a fallback, for BOTH ways this can fail: an identifier the table does not know, and
 *  a key the catalogue does not hold (the likelier case, and the reason `resolve()` below
 *  compares the result against the key rather than trusting it).
 *
 *  The maps are explicit rather than built by string concatenation so that the keys are
 *  greppable and reviewable. That alone does not make them visible to the key-existence
 *  guard in `tests/test_i18n.py` — its scanner only matches literal `msg('...')` call
 *  sites, and the sole call site here passes a variable. `_MAP_KEY_RE` in that file scans
 *  this module's map values specifically; keep the `<id>: 'message-key',` shape so it
 *  keeps matching. Without that scan these keys would rot exactly as the previous
 *  generation did when the templates using them were deleted. */

/** Button labels: the same present-tense messages as the Explore tab's buttons. */
export function choiceLabel(msg: Message, choice: components['schemas']['ExploreVoteRequest']['choice']): string {
  return choice === 'agree' ? msg('conv-vote-agree')
    : choice === 'disagree' ? msg('conv-vote-disagree')
      : msg('conv-vote-pass');
}

/** Phase identifiers as they appear in `scheduled_transition.target` and the phase DTOs. */
const PHASE_MESSAGES: Record<string, string> = {
  preparation: 'phase-label-preparation',
  submission: 'phase-label-submission',
  featured_selection: 'phase-label-featured_selection',
  argument_mapping: 'phase-label-argument_mapping',
  cleanup: 'phase-label-cleanup',
  // The server distinguishes the cleanup *window* from the cleanup phase; participants see
  // one concept, so both resolve to one message rather than minting a near-duplicate.
  cleanup_window: 'phase-label-cleanup',
  informed_voting: 'phase-label-informed_voting',
  public_results: 'phase-label-public_results',
  closed: 'phase-label-closed',
};

/** Workspace tab identifiers from `conversation_workspace.TAB_LABELS`. */
const TAB_MESSAGES: Record<string, string> = {
  vote: 'conv-tab-vote',
  results: 'conv-tab-results',
  arguments: 'conv-tab-arguments',
  'informed-voting': 'conv-tab-informed',
  'p6-results': 'conv-tab-preliminary',
};

/** Phase-route identifiers from `app.PHASE_ROUTES`. */
const ROUTE_MESSAGES: Record<string, string> = {
  default_7: 'phase-route-default_7',
  no_informed_vote: 'phase-route-no_informed_vote',
  short_results: 'phase-route-short_results',
};

function resolve(
  table: Record<string, string>,
  msg: Message,
  id: string | null | undefined,
  serverLabel?: string | null,
  params: (string | number)[] = [],
): string {
  // Object.hasOwn, not a bare lookup: a bare lookup reaches Object.prototype, so an id of
  // 'constructor' or 'toString' would hand a non-string to msg().
  const key = id && Object.hasOwn(table, id) ? table[id] : undefined;
  if (key) {
    const text = msg(key, ...params);
    // banana returns the key itself for a message it does not have, so an absent key or a
    // catalogue that failed to load would otherwise render `conv-tab-vote` to the user --
    // and for a tab, that string is its accessible name. Compare against the key rather
    // than against emptiness so ?uselang=qqx ('(conv-tab-vote)') still wins.
    if (text !== key) return text;
  }
  return serverLabel ?? id ?? '';
}

export const phaseLabel = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(PHASE_MESSAGES, msg, id, serverLabel);

export const tabLabel = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(TAB_MESSAGES, msg, id, serverLabel);

export const routeLabel = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(ROUTE_MESSAGES, msg, id, serverLabel);

/** Consultation-output identifiers from `app.OUTPUT_DEFINITIONS`, as they reach the
 *  conversation lane. Three tables rather than one key built from `output-${key}-label`:
 *  a concatenated key is invisible to the key-existence guard, which is the failure these
 *  tables exist to prevent. */
const OUTPUT_LABEL_MESSAGES: Record<string, string> = {
  'initial-clustering': 'output-initial-clustering-label',
  'argument-map': 'output-argument-map-label',
  'preliminary-results': 'output-preliminary-results-label',
  report: 'output-report-label',
  dataset: 'output-dataset-label',
};

const OUTPUT_TOOLTIP_MESSAGES: Record<string, string> = {
  'initial-clustering': 'output-initial-clustering-tooltip',
  'argument-map': 'output-argument-map-tooltip',
  'preliminary-results': 'output-preliminary-results-tooltip',
  report: 'output-report-tooltip',
  dataset: 'output-dataset-tooltip',
};

const OUTPUT_PENDING_MESSAGES: Record<string, string> = {
  'initial-clustering': 'output-initial-clustering-pending',
  'argument-map': 'output-argument-map-pending',
  'preliminary-results': 'output-preliminary-results-pending',
  report: 'output-report-pending',
  dataset: 'output-dataset-pending',
};

export const outputLabel = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(OUTPUT_LABEL_MESSAGES, msg, id, serverLabel);

export const outputTooltip = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(OUTPUT_TOOLTIP_MESSAGES, msg, id, serverLabel);

export const outputPending = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(OUTPUT_PENDING_MESSAGES, msg, id, serverLabel);

/** The phase each consultation output is produced in, from `app.OUTPUT_DEFINITIONS`. */
const OUTPUT_PHASE_MESSAGES: Record<string, string> = {
  'initial-clustering': 'output-initial-clustering-phase',
  'argument-map': 'output-argument-map-phase',
  'preliminary-results': 'output-preliminary-results-phase',
  report: 'output-report-phase',
  dataset: 'output-dataset-phase',
};

const OUTPUT_METHOD_MESSAGES: Record<string, string> = {
  'initial-clustering': 'output-initial-clustering-method',
  'argument-map': 'output-argument-map-method',
  'preliminary-results': 'output-preliminary-results-method',
  report: 'output-report-method',
  dataset: 'output-dataset-method',
};

/** Output status values: `provisional` or `final`. */
const OUTPUT_STATUS_MESSAGES: Record<string, string> = {
  provisional: 'output-status-provisional',
  final: 'output-status-final',
};

export const outputPhase = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(OUTPUT_PHASE_MESSAGES, msg, id, serverLabel);

export const outputMethod = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(OUTPUT_METHOD_MESSAGES, msg, id, serverLabel);

export const outputStatus = (msg: Message, id: string | null | undefined) =>
  resolve(OUTPUT_STATUS_MESSAGES, msg, id, id);

/** Public moderation-log values from `app._moderation_log_rows` (services/moderation_log.py).
 *  Keyed by the schema's enum, so an action added to the API without a label fails the
 *  typecheck rather than reaching the page as its raw token. `other` labels an action this
 *  page does not know -- one the server added after the bundle was built. */
const MODLOG_ACTION_MESSAGES: Record<components['schemas']['ModerationLogEvent']['action'] | 'other', string> = {
  Banned: 'modlog-action-banned',
  Unbanned: 'modlog-action-unbanned',
  StatementApproved: 'modlog-action-statement-approved',
  StatementRejected: 'modlog-action-statement-rejected',
  StatementWaiting: 'modlog-action-statement-waiting',
  StatementsApprovedBySetting: 'modlog-action-setting-approved',
  StatementCorrected: 'modlog-action-statement-corrected',
  ReportRegenerated: 'modlog-action-report-regenerated',
  ReportVersionWithdrawn: 'modlog-action-report-version-withdrawn',
  ArgumentHidden: 'modlog-action-argument-hidden',
  ArgumentRestored: 'modlog-action-argument-restored',
  ArgumentDeleted: 'modlog-action-argument-deleted',
  other: 'modlog-action-other',
};

const MODLOG_SCOPE_MESSAGES: Record<string, string> = {
  conversation: 'modlog-scope-conversation',
};

/** An unknown action gets the generic label; its API token stays the last resort, for a
 *  catalogue that failed to load. */
export const moderationAction = (msg: Message, id: string | null | undefined) =>
  resolve(MODLOG_ACTION_MESSAGES, msg, id && Object.hasOwn(MODLOG_ACTION_MESSAGES, id) ? id : 'other', id);

export const moderationScope = (msg: Message, id: string | null | undefined) =>
  resolve(MODLOG_SCOPE_MESSAGES, msg, id, id);

/** Access-policy values from `Conversation.access_policy`, as they reach the admin DTOs.
 *
 *  The column is the legacy representation and is recomputed on every save from the
 *  explicit gating settings (`services/admin_settings.py`): `demo` stays `demo`, anything
 *  gated becomes `invite_only` whatever its gating type, everything else `public`. The
 *  words below therefore describe the three states that value can stand for, not the
 *  invitation list specifically. */
const ACCESS_POLICY_MESSAGES: Record<string, string> = {
  public: 'admin-common-policy-open',
  invite_only: 'admin-common-policy-invited',
  demo: 'admin-common-policy-practice',
};

export const accessPolicyLabel = (msg: Message, id: string | null | undefined) =>
  resolve(ACCESS_POLICY_MESSAGES, msg, id, id);

/** The kind of restriction of a gated consultation (`gatingType`), in the words the
 *  Settings > Access radio uses for the same answer. */
const GATING_TYPE_MESSAGES: Record<string, string> = {
  invite_only: 'admin-access-admission-invited',
  voucher: 'admin-access-admission-voucher',
  wiki_based: 'admin-access-admission-wiki',
};

/** Who gets in, for a list of consultations: a gated one is named by its kind of
 *  restriction, because `accessPolicy` says `invite_only` for all three kinds. A row with
 *  no gating type -- not gated, practice, or a migrated row gated with no type yet -- keeps
 *  the access-policy words. */
export const accessKindLabel = (msg: Message, accessPolicy: string | null | undefined, gatingType: string | null | undefined) =>
  resolve(GATING_TYPE_MESSAGES, msg, accessPolicy === 'demo' ? null : gatingType, accessPolicyLabel(msg, accessPolicy));

/** The operator's role on one consultation, as `_conversation_role_label` (app.py) words
 *  it. The server string is the display label as well as the identifier, and the console
 *  does not use it: it says "Site admin" where the server says "Global admin" (spec: the
 *  interface never shows the internal name of a role). The server is untouched, so the
 *  two ends keep disagreeing on purpose and the mapping lives here. */
const ROLE_MESSAGES: Record<string, string> = {
  'Global admin': 'admin-shell-role-site-admin',
  organizer: 'admin-shell-role-organizer',
  moderator: 'admin-shell-role-moderator',
  Organizer: 'admin-shell-role-organizer',
  Moderator: 'admin-shell-role-moderator',
};

export const roleLabel = (msg: Message, id: string | null | undefined) =>
  resolve(ROLE_MESSAGES, msg, id, id);

/** The same phase effect describes the current phase and what a move opens or closes.
 *  app.PHASE_SEQUENCE also supplies the English fallback for newer identifiers. */
const PHASE_EFFECT_MESSAGES: Record<string, string> = {
  preparation: 'adminconv-effect-preparation',
  submission: 'adminconv-effect-submission',
  featured_selection: 'adminconv-effect-featured_selection',
  argument_mapping: 'adminconv-effect-argument_mapping',
  cleanup: 'adminconv-effect-cleanup',
  informed_voting: 'adminconv-effect-informed_voting',
  public_results: 'adminconv-effect-public_results',
};

export const phaseEffect = (msg: Message, id: string, fallback: string) =>
  resolve(PHASE_EFFECT_MESSAGES, msg, id, fallback);

/** Checklists for guided moves and final publication share the all_featured check. */
const READINESS_MESSAGES: Record<string, string> = {
  all_featured: 'precond-all_featured',
  seeds: 'precond-seeds',
  intro: 'precond-intro',
  access: 'precond-access',
  modpolicy: 'precond-modpolicy',
  mods: 'precond-mods',
  live: 'precond-live',
  no_submit: 'precond-no_submit',
  no_agree: 'precond-no_agree',
  spectrum: 'precond-spectrum',
  ready_curate: 'precond-ready_curate',
  no_more_feat: 'precond-no_more_feat',
  no_more_stmt: 'precond-no_more_stmt',
  args_visible: 'precond-args_visible',
  args_collected: 'precond-args_collected',
  args_close: 'precond-args_close',
  ready_moderate: 'precond-ready_moderate',
  args_modded: 'precond-args_modded',
  reinvite: 'precond-reinvite',
  newcomers: 'precond-newcomers',
  ran_long: 'precond-ran_long',
  public: 'precond-public',
  no_identity: 'precond-no_identity',
  disclosure: 'precond-disclosure',
  inform: 'precond-inform',
  final: 'precond-final',
  cleanup_reviewed_results: 'adminconv-cleanup-li1',
  cleanup_moderated_flagged: 'adminconv-cleanup-li2',
  cleanup_reviewed_exclusions: 'adminconv-cleanup-li3',
  cleanup_report_intro: 'adminconv-cleanup-li4',
  phase6_initialized: 'adminconv-cleanup-p6',
};

export const readinessLabel = (msg: Message, id: string | null | undefined, serverLabel?: string | null) =>
  resolve(READINESS_MESSAGES, msg, id, serverLabel);

/** The Overview's phase statistic tiles, by the `key` the lifecycle read sends for each
 *  (`app._phase_tiles`). The tile's `params` fill the label's message, `noteParams` the
 *  note's; the English `label` and `note` beside them are only the fallback for a tile
 *  this table does not know. `tests/test_phase_stats.py` reads the identifiers below and
 *  fails for a tile the server sends without an entry here. */
const TILE_LABEL_MESSAGES: Record<string, string> = {
  responded: 'adminconv-tile-responded',
  votes_cast: 'adminconv-tile-votes-cast',
  statements: 'adminconv-tile-statements',
  avg_votes: 'adminconv-tile-avg-votes',
  median_votes: 'adminconv-tile-median-votes',
  featured_selected: 'adminconv-tile-featured-selected',
  candidate_statements: 'adminconv-tile-candidate-statements',
  responded_explore: 'adminconv-tile-responded-explore',
  featured_statements: 'adminconv-tile-featured-statements',
  pro_arguments: 'adminconv-tile-pro-arguments',
  con_arguments: 'adminconv-tile-con-arguments',
  contributors: 'adminconv-tile-contributors',
  rating_arguments: 'adminconv-tile-rating-arguments',
  statements_seeded: 'adminconv-tile-statements-seeded',
  voted_this_round: 'adminconv-tile-voted-this-round',
  informed_votes: 'adminconv-tile-informed-votes',
};

const TILE_NOTE_MESSAGES: Record<string, string> = {
  featured_selected: 'adminconv-tile-featured-recommended',
};

type StatTile = components['schemas']['AdminLifecycle']['statistics']['groups'][number]['tiles'][number];

export const tileLabel = (msg: Message, tile: StatTile) =>
  resolve(TILE_LABEL_MESSAGES, msg, tile.key, tile.label, tile.params);

/** '' when the tile has no note. */
export const tileNote = (msg: Message, tile: StatTile) =>
  resolve(TILE_NOTE_MESSAGES, msg, tile.note === null ? null : tile.key, tile.note, tile.noteParams ?? []);

/** Rule 4 of `plan_i18n.md`: an API error's `message` is for developers, never for the page.
 *
 *  Each form that can fail maps the error's `code` to its own copy, and anything it does not
 *  know — a new code, a rate limit, a network failure that never reached the server — gets
 *  that form's generic message rather than the server's English. That generic message is
 *  the table's `_fallback` entry, kept in the table rather than beside it so that the audience
 *  and key-existence scans see it, and passed where the other helpers pass the server label,
 *  so `resolve()` never sees server text. */
function apiErrorCode(error: unknown) {
  return error instanceof ApiContractError ? error.code : null;
}

/** `POST /conversations/<slug>/statements`, from the Explore composer. */
const STATEMENT_ERROR_MESSAGES: Record<string, string> = {
  statement_quota_exceeded: 'conv-err-proposal-limit',
  // Closed by the organizer while the composer was open (#304 part a): the text stays in
  // the box, and a rewording is still possible.
  new_statements_closed: 'conv-err-new-statements-closed',
  unknown_parent_statement: 'conv-err-original-unavailable',
  // Identical text is already in the consultation, so nothing was added and resending the
  // same wording is refused every time. Say it is already there rather than inviting a retry.
  statement_exists: 'conv-err-statement-exists',
  // The statement was sent and may have landed. Nothing reconciles the pending attempt, so
  // pressing submit again only brings this message back, and edited text under the same key
  // comes back as an idempotency conflict: the same case, so the same message. It tells the
  // participant they need not send it again, rather than inviting a retry.
  command_outcome_unknown: 'conv-err-outcome-unknown',
  idempotency_conflict: 'conv-err-outcome-unknown',
  // Nothing was sent upstream, and the server says a retry with the same key is safe.
  upstream_unavailable: 'conv-err-submit-statement',
  // Refusals a retry cannot change: voting has closed or the participant has not joined
  // (409), or they are banned from this consultation (403).
  conflict: 'conv-err-submissions-closed',
  forbidden: 'conv-err-submissions-closed',
  // A session that expired mid-consultation: a retry fails the same way, so say to log in.
  unauthorized: 'common-err-nologin',
  // Maintenance mode (#619): nothing was saved, and a retry after the pause will work.
  maintenance: 'maintenance-error',
  read_only: 'read-only-error',
  // Refused until the consent is ticked (#518, Q73); the tick takes the focus.
  consent_required: 'conv-consent-needed',
  _fallback: 'conv-err-submit-statement',
};

/** `GET /conversations/<slug>/workspace`, when it fails with anything but a sign-in or an
 *  access refusal, which have their own pages. A 401 redirects to the login before it gets
 *  here, so it has no entry. */
const WORKSPACE_ERROR_MESSAGES: Record<string, string> = {
  not_found: 'errorpage-404-message',
  // Maintenance mode (#619), under the heading errorpage-503-title.
  maintenance: 'errorpage-503-message',
  read_only: 'read-only-error',
  _fallback: 'conv-unavailable-body',
};

/** `POST /conversations/<slug>/participation`, on the join form. An access refusal
 *  (`access_required`) replaces the form with the refusal page; the join's own eligibility
 *  codes get the general line while the entry page is read again. */
const JOIN_ERROR_MESSAGES: Record<string, string> = {
  pseudonym_unavailable: 'accept-js-taken',
  join_closed: 'accept-err-closed',
  // The session expired while the form was open.
  unauthorized: 'common-err-nologin',
  maintenance: 'maintenance-error',
  read_only: 'read-only-error',
  _fallback: 'accept-err-join',
};

export const statementErrorCopy = (msg: Message, error: unknown) =>
  resolve(STATEMENT_ERROR_MESSAGES, msg, apiErrorCode(error), msg(STATEMENT_ERROR_MESSAGES._fallback!));

export const workspaceErrorCopy = (msg: Message, error: unknown) =>
  resolve(WORKSPACE_ERROR_MESSAGES, msg, apiErrorCode(error), msg(WORKSPACE_ERROR_MESSAGES._fallback!));

export const joinErrorCopy = (msg: Message, error: unknown) =>
  resolve(JOIN_ERROR_MESSAGES, msg, apiErrorCode(error), msg(JOIN_ERROR_MESSAGES._fallback!));

type FieldRefusalCode = NonNullable<components['schemas']['ValidationFailedDetails']['codes']>[string];

/** A field's refusal in a 400 `validation_failed`, by the code the server sends for it in
 *  `details.codes` (#454). Only the eligibility policy sends one so far
 *  (`services/eligibility_policies.py`); every other field keeps the server's text until it
 *  does too. Keyed by the codes openapi.json lists, so a code added there without a message
 *  here fails the type check. */
const FIELD_REFUSAL_MESSAGES: Record<FieldRefusalCode, string> = {
  eligibility_policy_unlisted: 'admin-access-policy-refused-unlisted',
  eligibility_policies_unavailable: 'admin-access-policy-unavailable',
  eligibility_policies_not_configured: 'admin-access-policy-not-configured',
};

/** '' for a code the table does not know, or a key the catalogue lacks. */
export const fieldRefusal = (msg: Message, code: string | null | undefined) =>
  resolve(FIELD_REFUSAL_MESSAGES, msg, code, '');

/** The per-field messages of a 400 `validation_failed`, keyed by the request field: a field
 *  whose code this table knows in the reader's language, any other in the server's text. */
export function refusedFields(msg: Message, error: unknown): Record<string, string[]> {
  if (!(error instanceof ApiContractError) || error.code !== 'validation_failed') return {};
  const details = error.details as components['schemas']['ValidationFailedDetails'] | undefined;
  const fields = {...details?.fields};
  for (const [field, code] of Object.entries(details?.codes ?? {})) {
    const text = fieldRefusal(msg, code);
    if (text) fields[field] = [text];
  }
  return fields;
}

/** One set of category labels in the participant picker and the moderation queue. */
export function flagCategoryLabels(msg: Message): Record<components['schemas']['ContentFlagCategory'], string> {
  return {
    personal_attack: msg('conv-flag-cat-personal'),
    privacy: msg('conv-flag-cat-privacy'),
    off_topic: msg('conv-flag-cat-offtopic'),
    unclear: msg('conv-flag-cat-unclear'),
    other: msg('conv-flag-cat-other'),
  };
}
