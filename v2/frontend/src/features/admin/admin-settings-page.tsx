import {useCallback, useEffect, useId, useRef, useState, type FormEvent, type ReactNode} from 'react';
import {useMutation, useQuery, useQueryClient, useSuspenseQuery, type QueryClient} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {
  adminEligibilityPoliciesQuery,
  adminLifecycleQuery,
  adminSettingsQuery,
  adminStatementWorkspaceQuery,
  putAdminNewStatements,
  putAdminReminderChannels,
  putAdminSettings,
  putAdminStatementModerationPolicy,
} from '../../api/queries';
import {ExportConfiguration} from './round-configuration';
import {ConsultationSetup, setupFields, type Setup} from './consultation-setup';
import {AdminComing} from './admin-coming';
import {InternalLink} from '../../internal-link';
import {MarkdownTextEditor} from './lazy-markdown-text-editor';
import {AdminShell} from './admin-shell';
import type {Announcer} from './admin-announcer';
import {AdminTabStrip, type SectionTab} from './admin-tab-strip';
import {
  DEFAULT_POLICY_ID, EligibilityPolicyField, EligibilityPolicyValue, refreshPoliciesAfterRefusal,
} from './eligibility-policy-field';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {useMessage, type Message} from '../../i18n/messages';
import {refusedFields} from '../../i18n/server-labels';

type Settings = components['schemas']['AdminSettings'];
type Policy = Settings['conversation']['accessPolicy'];
type GatingType = Settings['conversation']['gatingType'];
type Tier = Settings['recommendations']['tier'];
type Workspace = components['schemas']['AdminStatementWorkspace'];

/** Which Settings tab a page is. The route decides; the page never reads the URL. */
export type SettingsTab = 'basics' | 'access' | 'invitations' | 'vouchers' | 'roles' | 'beta';

/** The answers to "who can take part" that this page offers, as one value.
 *
 * `gated` and `gatingType` travel separately on the wire, but only four of their
 * combinations are ones the server accepts from a new write today: not gated (no type),
 * gated with `invite_only`, with `voucher`, or with `wiki_based`. Keeping the answer as a
 * single radio value is what makes the impossible fifth combination -- gated with no type
 * -- unreachable from the page: the server refuses it for any row that is not already
 * gated ("a gated conversation needs a gating type", `services/admin_settings.py`).
 *
 * One of the five is carried but never offered: `unset` is the read-back of a legacy row
 * that is gated with no stored type; such a row may be saved unchanged (the server's own
 * exception for it), so the page carries that state rather than silently rewriting it. It
 * does not appear as a greyed control: a control that cannot be operated is still a tab
 * stop, is still announced as a radio, and invites a click that does nothing. A row already
 * storing `unset` keeps it -- nothing here rewrites it -- but it shows as no answer selected.
 *
 * `wiki_based` admits by an invitation or the account's canivote verdict
 * (`services/access.py`, #406 part b). It is offered on every consultation that is not a
 * practice one (owner, 2026-12-09, S1), with the policy picker under it; the server refuses
 * a wiki-based save with no policy (Q126). */
type Admission = 'anyone' | 'invite_only' | 'voucher' | 'wiki_based' | 'unset';

/** What does not exist yet, said in prose rather than mimed with a dead control.
 *
 * A control that saves a value nothing reads is the same bug as a control the server
 * silently ignores: the organizer is told their answer took effect and no page ever acts
 * on it. `information`, `results_shared` and `show_usernames` are written and
 * read back by the settings endpoint and by nothing else -- no participant-facing page,
 * lane query, about payload, results report or identity-reveal step consults them -- so
 * what they promise is named here instead of offered. `announce` is read: the overview
 * lists an announced restricted consultation while it can be joined
 * (`services/conversation_lanes.py`, #405 part a), so it is offered, as the Announce
 * checkbox on Access (owner B5-3). `access_request_text` is the
 * exception: a participant who joined and lost access sees it as written, in the
 * access-lost notice of the workspace (#405 part c); this page does not edit it yet. The
 * stored values still travel out and back untouched (see the mutation below): the page
 * stops asking about them, it does not clear them.
 *
 * Hardcoded English on purpose: a placeholder for unshipped functionality gets no message
 * key and no qqq entry, so translators are not asked to carry a string that leaves again
 * when the functionality lands (`.claude/admin-review/message-key-convention.md`). */
const COMING_VISIBILITY = {what: 'choosing what else people without access can see, and what to tell them', issue: 405};
const COMING_REVEAL = {what: 'participants choosing to show their username', issue: 405};

type ReminderChannels = components['schemas']['ReminderChannels'];

/** The reminder-channel choices, in the order the radio group shows them (owner Q162). */
const REMINDER_CHANNEL_LABELS = {
  email: 'admin-settings-reminders-email',
  talk: 'admin-settings-reminders-talk',
  both: 'admin-settings-reminders-both',
} as const satisfies Record<ReminderChannels, string>;

function admissionOf(conversation: Settings['conversation']): Admission {
  if (!conversation.gated) return 'anyone';
  return conversation.gatingType ?? 'unset';
}

function admissionWire(admission: Admission): {gated: boolean; gatingType: GatingType} {
  if (admission === 'anyone') return {gated: false, gatingType: null};
  if (admission === 'unset') return {gated: true, gatingType: null};
  return {gated: true, gatingType: admission};
}

function admissionLabel(msg: Message, admission: Admission): string {
  switch (admission) {
    case 'anyone': return msg('admin-access-admission-anyone');
    case 'invite_only': return msg('admin-access-admission-invited');
    case 'voucher': return msg('admin-access-admission-voucher');
    case 'wiki_based': return msg('admin-access-admission-wiki');
    default: return '—';
  }
}

/** What the organizer has changed on Basics or Access and not saved yet: only the fields
 *  that were touched, so everything else is always read from the server's latest answer.
 *
 *  Each tab is its own route, so switching tabs unmounts the page. The draft is therefore
 *  kept above the routes, per query client and per consultation, and a tab picks it up
 *  again when it mounts: an edit on Basics survives a look at Access and back. A Save takes
 *  the saved tab's fields out of the draft; the other tab's unsaved edits stay. */
type Draft = Setup & {
  title?: string;
  shortTitle?: string;
  introMarkdown?: string;
  outroMarkdown?: string;
  accessPolicy?: Policy;
  tier?: Tier;
  strictModeration?: boolean;
  reminderChannels?: ReminderChannels;
  newStatementsClosed?: boolean;
  admission?: Admission;
  announce?: boolean;
  eligibilityEventId?: string;
  eligibilityLabel?: string;
};

/** The fields each tab shows and saves. A Save sends the server's current value for every
 *  other field, never this page's copy of it. */
const TAB_FIELDS = {
  basics: ['homeWiki', 'homeLanguage', 'argumentTarget', 'title', 'shortTitle', 'introMarkdown', 'outroMarkdown', 'accessPolicy', 'tier'],
  access: ['admission', 'announce', 'eligibilityEventId', 'eligibilityLabel'],
} as const satisfies Record<'basics' | 'access', readonly (keyof Draft)[]>;

const drafts = new WeakMap<QueryClient, Map<number, Draft>>();

function useSettingsDraft(conversationId: number) {
  const queryClient = useQueryClient();
  const [draft, setDraftState] = useState<Draft>(
    () => drafts.get(queryClient)?.get(conversationId) ?? {},
  );
  useEffect(() => {
    let store = drafts.get(queryClient);
    if (!store) drafts.set(queryClient, store = new Map());
    store.set(conversationId, draft);
  }, [queryClient, conversationId, draft]);
  const setDraft = useCallback((update: (current: Draft) => Draft) => setDraftState(update), []);
  return [draft, setDraft] as const;
}

/** The complete settings representation the endpoint takes, as the server last stored it. */
function storedBody(settings: Settings) {
  const {conversation} = settings;
  return {
    title: conversation.title,
    shortTitle: conversation.shortTitle ?? '',
    ...setupFields(conversation),
    introMarkdown: conversation.introMarkdown,
    outroMarkdown: conversation.outroMarkdown,
    accessPolicy: conversation.accessPolicy,
    eligibilityEventId: settings.eligibility.eventId,
    eligibilityLabel: settings.eligibility.label ?? '',
    recommendationTier: settings.recommendations.tier,
    gated: conversation.gated,
    gatingType: conversation.gatingType,
    announce: conversation.announce,
    information: conversation.information,
    resultsShared: conversation.resultsShared,
    showUsernames: conversation.showUsernames,
    accessRequestText: conversation.accessRequestText,
  };
}

/**
 * The Settings tabs, in the order the strip shows them: Basics · Access · Invitations ·
 * Access codes · Roles · Beta.
 *
 * Invitations is always there: whatever the answer to "who gets in", a consultation can
 * hold stored invitations, and that page is where they are read and removed. When the
 * invitation list is not the answer, the tab looks like every other tab and its page greys
 * its content instead (`AdminInvitationsPage`). Access codes is there only on a consultation
 * gated on access codes, which is the one kind that has codes to manage -- and on its own
 * page, reached by an old link after the answer changed, so the strip still marks the page
 * the reader is on. Each tab has its own id, so each page marks exactly one tab as current.
 *
 * The Access codes page keeps the address `…/settings/vouchers`: "voucher" was the earlier
 * word for an access code, and the address is not shown to anyone. */
function settingsTabs(
  conversationId: number, gatingType: GatingType, tab: SettingsTab, msg: Message,
): SectionTab[] {
  const base = `/admin/conversations/${conversationId}/settings`;
  return [
    {id: 'basics', label: msg('admin-settings-tab-basics'), href: `${base}/basics`},
    {id: 'access', label: msg('admin-access-heading'), href: `${base}/access`},
    {id: 'invitations', label: msg('admin-settings-tab-invitations'), href: `${base}/invitations`},
    ...(gatingType === 'voucher' || tab === 'vouchers'
      ? [{id: 'vouchers', label: msg('admin-settings-tab-vouchers'), href: `${base}/vouchers`}]
      : []),
    {id: 'roles', label: msg('admin-settings-tab-roles'), href: `${base}/roles`},
    {id: 'beta', label: msg('admin-settings-tab-beta'), href: `${base}/beta`},
  ];
}

/** The message key that names a tab, so the strip and the breadcrumb say the same thing
 *  about the same page. */
function settingsTabKey(tab: SettingsTab): string {
  switch (tab) {
    case 'basics': return 'admin-settings-tab-basics';
    case 'access': return 'admin-access-heading';
    case 'invitations': return 'admin-settings-tab-invitations';
    case 'vouchers': return 'admin-settings-tab-vouchers';
    case 'roles': return 'admin-settings-tab-roles';
    case 'beta': return 'admin-settings-tab-beta';
  }
}

/** The frame every Settings page sits in: the console shell, the section heading and the
 *  tab strip, with the page's own content under it. On every tab an h1 "Settings" and the
 *  strip; no heading repeats the tab's name, which the strip's current tab and the
 *  breadcrumb already say. */
export function AdminSettingsFrame({announcer, children, conversationId, gatingType, lifecycle, tab, toast}: {
  announcer?: Announcer | undefined;
  children: ReactNode;
  conversationId: number;
  gatingType: GatingType;
  lifecycle: components['schemas']['AdminLifecycle'];
  tab: SettingsTab;
  toast?: ReactNode;
}) {
  const msg = useMessage();
  return (
    <AdminShell
      title={msg('adminconv-doc-title', lifecycle.conversation.title)}
      data={lifecycle}
      gatingType={gatingType}
      section="settings"
      subPage={msg(settingsTabKey(tab))}
      toast={toast}
      announcer={announcer}
    >
      <div className="admin-page settings-page">
        <h1>{msg('admin-settings-heading')}</h1>
        <AdminTabStrip label={msg('admin-settings-tabs-aria')}
          tabs={settingsTabs(conversationId, gatingType, tab, msg)}
          current={tab} />
        {children}
      </div>
    </AdminShell>
  );
}

/** The Approval section, moved here from the statements page (#478, decision a).
 *
 * The moderation policy is not one of the fields the settings endpoint takes, so it is
 * written by its own request -- `{mode}` on `PUT …/statement-moderation-policy` -- but
 * not by its own button: Basics has one Save, which sends this request when, and only when,
 * the chosen answer differs from what is stored (see `AdminSettingsPage`). The section is part
 * of the settings form and has no form of its own; a nested form is invalid HTML, and its
 * submit would also reach the settings form.
 *
 * It reads the stored mode from the statements workspace (`moderationPolicy.mode`), which
 * is why this tab runs that query. `strict` is the page's unsaved answer, or null while it
 * is the stored one.
 *
 * Only a viewer who may edit the settings (an organizer or a site admin, the settings
 * endpoint's `capabilities.edit`) may change the policy; the server refuses anyone else.
 * A moderator sees the stored answer as text.
 *
 * "New statements closed" (#304 part a) sits in the same section: it is the settings
 * endpoint's `newStatementsClosed`, written by its own request on the same Save. */
function ApprovalSection({conversationId, canEdit, strict, onChange, closed, onClosedChange}: {
  conversationId: number;
  canEdit: boolean;
  strict: boolean | null;
  onChange: (strict: boolean) => void;
  closed: boolean;
  onClosedChange: (closed: boolean) => void;
}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(adminStatementWorkspaceQuery(conversationId));
  const stored = data.moderationPolicy.mode === 'moderate';
  // Both answers are named, so neither reads as the absence of the other (owner, #252).
  const choiceLabel = (moderate: boolean) =>
    msg(moderate ? 'stmts-moderation-moderate' : 'stmts-moderation-auto');
  return (
    <section aria-labelledby="settings-approval">
      <h2 id="settings-approval">{msg('stmts-modsettings-heading')}</h2>
      {canEdit && data.moderationPolicy.available ? <fieldset className="access-choices">
        <legend>{msg('stmts-moderation-legend')}</legend>
        {[true, false].map((moderate) => (
          <label className="access-choice" key={String(moderate)}>
            <input type="radio" name="statement_moderation"
              value={moderate ? 'moderate' : 'auto_approve'}
              checked={(strict ?? stored) === moderate} onChange={() => onChange(moderate)} />
            <span>{choiceLabel(moderate)}</span>
          </label>
        ))}
      </fieldset> : <SettingValue label={msg('stmts-moderation-legend')}
        value={data.moderationPolicy.available ? choiceLabel(stored) : ''} />}
      {canEdit ? <label className="checkbox-label">
        <input
          type="checkbox"
          name="new_statements_closed"
          checked={closed}
          onChange={(event) => onClosedChange(event.target.checked)}
        />
        {msg('stmts-new-closed-label')}
      </label> : <SettingValue label={msg('stmts-new-closed-label')}
        value={closed ? msg('admin-settings-value-yes') : msg('admin-settings-value-no')} />}
    </section>
  );
}

/** Which channels this consultation's reminders may use (owner Q161-Q163): the organizer's
 *  choice, saved by the Basics Save through its own endpoint. A participant still ticks
 *  channels on joining; they get a reminder only on a ticked channel this allows. */
function RemindersSection({canEdit, value, onChange}: {
  canEdit: boolean;
  value: ReminderChannels;
  onChange: (channels: ReminderChannels) => void;
}) {
  const msg = useMessage();
  const ids = useId();
  return (
    <section aria-labelledby={`${ids}-reminders`}>
      <h2 id={`${ids}-reminders`}>{msg('admin-settings-reminders-heading')}</h2>
      {canEdit ? <fieldset className="access-choices" aria-describedby={`${ids}-reminders-hint`}>
        <legend>{msg('admin-settings-reminders-legend')}</legend>
        {(Object.keys(REMINDER_CHANNEL_LABELS) as ReminderChannels[]).map((choice) => (
          <label className="access-choice" key={choice}>
            <input type="radio" name="reminder_channels" value={choice}
              checked={value === choice} onChange={() => onChange(choice)} />
            <span>{msg(REMINDER_CHANNEL_LABELS[choice])}</span>
          </label>
        ))}
      </fieldset> : <SettingValue label={msg('admin-settings-reminders-legend')}
        value={msg(REMINDER_CHANNEL_LABELS[value])} />}
      <p className="settings-hint" id={`${ids}-reminders-hint`}>{msg('admin-settings-reminders-hint')}</p>
    </section>
  );
}

/** A setting shown as its value, for a viewer who may not change it: text, not a disabled
 *  control, so nothing on the page looks as if it could be operated when it cannot. */
/** An organizer text shown to a viewer who may not change it: rendered exactly as
 *  participants see it. The HTML is the server-sanitised text the settings endpoint
 *  returns, which the participant pages render the same way, with the same class. */
function SettingHtml({label, html, className}: {label: string; html: string; className: string}) {
  return (
    <div className="access-answer">
      <p className="access-answer-legend">{label}</p>
      {html === '' ? <p className="access-answer-value">—</p>
        : <div className={`settings-value-html ${className}`} dangerouslySetInnerHTML={{__html: html}} />}
    </div>
  );
}

export function SettingValue({label, value}: {label: string; value: string}) {
  return (
    <div className="access-answer">
      <p className="access-answer-legend">{label}</p>
      <p className="access-answer-value settings-value">{value === '' ? '—' : value}</p>
    </div>
  );
}

/** A refusal of the moderation-policy request, told apart from a refusal of the settings
 *  request so each is shown where it belongs. */
class PolicySaveError extends Error {
  /** `settingsChanged` is the settings receipt's answer when that request was sent and
   *  succeeded first, or null when it was not sent: a partial save says both outcomes. */
  constructor(readonly failure: unknown, readonly settingsChanged: boolean | null) {
    super('The moderation policy could not be saved.');
  }
}

/** The status-line text for a refused moderation-policy request. */
function policyErrorMessage(msg: Message, failure: unknown): string {
  if (failure instanceof ApiContractError && failure.code === 'upstream_unavailable') {
    return msg('flash-modsettings-failed');
  }
  // The one refusal a retry could make worse: Polis may already hold the new mode.
  if (failure instanceof ApiContractError && failure.code === 'command_outcome_unknown') {
    return msg('admin-settings-policy-unknown');
  }
  return msg('admin-settings-policy-failed');
}

export function AdminSettingsPage({conversationId, csrfToken, tab = 'basics'}: {
  conversationId: number; csrfToken: string; tab?: 'basics' | 'access' | undefined;
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const options = adminSettingsQuery(conversationId);
  const {data} = useSuspenseQuery(options);
  // The console shell frames the page, and the frame is built from the lifecycle DTO.
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  // Every field shows the unsaved edit when there is one and the server's value otherwise,
  // so a field nobody touched follows whatever the server last said.
  const [draft, setDraft] = useSettingsDraft(conversationId);
  const title = draft.title ?? data.conversation.title;
  const shortTitle = draft.shortTitle ?? data.conversation.shortTitle ?? '';
  const introMarkdown = draft.introMarkdown ?? data.conversation.introMarkdown;
  const outroMarkdown = draft.outroMarkdown ?? data.conversation.outroMarkdown;
  const accessPolicy = draft.accessPolicy ?? data.conversation.accessPolicy;
  const admission = draft.admission ?? admissionOf(data.conversation);
  const eligibilityEventId = draft.eligibilityEventId ?? data.eligibility.eventId;
  const eligibilityLabel = draft.eligibilityLabel ?? (data.eligibility.label ?? '');
  const tier = draft.tier ?? data.recommendations.tier;
  // The strict-moderation answer once the checkbox has been touched; null until then, and
  // again after a save, when the checkbox shows what is stored.
  const strictModeration = draft.strictModeration ?? null;
  const reminderChannels = draft.reminderChannels ?? data.conversation.reminderChannels;
  const newStatementsClosed = draft.newStatementsClosed ?? data.conversation.newStatementsClosed;
  const workspaceOptions = adminStatementWorkspaceQuery(conversationId);
  // Who may change anything here, strict moderation included: an organizer or a site admin
  // (the server's `_can_organize`). A moderator sees every answer as text.
  const canEdit = data.capabilities.edit;
  const [confirming, setConfirming] = useState(false);
  // Which question the organizer answered with Continue for the Save now on its way:
  // 'started', 'plain', or null when the Save was sent without a question.
  const answered = useRef<'started' | 'plain' | null>(null);
  const confirmRef = useRef<HTMLDivElement>(null);
  const saveRef = useRef<HTMLButtonElement>(null);
  const wasConfirming = useRef(false);
  const summaryRef = useRef<HTMLDivElement>(null);
  const ids = useId();
  // Only a site admin moves a consultation into or out of the Practice Environment (#472);
  // everyone else sees whether it is in it, as a fact, never as a choice.
  const canSwitchDemo = data.capabilities.switchDemo;
  const practice = accessPolicy === 'demo';
  const stored = admissionOf(data.conversation);
  // The endpoint takes one of three complete key sets and refuses anything else
  // ("Provide the complete settings representation.", `api/admin_routes.py`), so dropping
  // keys from the body is not an option: the whole save would 400. A Save therefore sends
  // the whole representation -- built from a fresh read of the server, not from this
  // page's copy, with only this tab's own edits laid over it. A field the tab does not show
  // (the admission answer, from Basics) can then never be written back from a stale copy;
  // the five settings nothing reads travel back exactly as the server holds them.
  const gated = admission !== 'anyone';
  const ownFields = tab === 'access' ? TAB_FIELDS.access : TAB_FIELDS.basics;

  /** This tab's edits, as request fields. */
  function ownEdits(): Partial<ReturnType<typeof storedBody>> {
    const edits: Partial<ReturnType<typeof storedBody>> = {};
    if (tab === 'access') {
      if (draft.admission !== undefined) Object.assign(edits, admissionWire(draft.admission));
      // Announce is an answer about a restricted consultation only (owner B5-3): a tick
      // made before the answer went back to "anyone" is not sent, and the server stores
      // none for an open consultation (`services/admin_settings.py`).
      // A consultation that becomes restricted on this Save is announced only by a tick on
      // this page, never by a value stored from before it was open.
      if (gated && draft.announce !== undefined) edits.announce = draft.announce;
      else if (gated && !data.conversation.gated) edits.announce = false;
      if (draft.eligibilityEventId !== undefined) edits.eligibilityEventId = draft.eligibilityEventId;
      if (draft.eligibilityLabel !== undefined) edits.eligibilityLabel = draft.eligibilityLabel;
    } else {
      if (draft.title !== undefined) edits.title = draft.title;
      Object.assign(edits, setupFields(draft));
      if (draft.shortTitle !== undefined) edits.shortTitle = draft.shortTitle;
      if (draft.introMarkdown !== undefined) edits.introMarkdown = draft.introMarkdown;
      if (draft.outroMarkdown !== undefined) edits.outroMarkdown = draft.outroMarkdown;
      if (draft.accessPolicy !== undefined) edits.accessPolicy = draft.accessPolicy;
      if (draft.tier !== undefined) edits.recommendationTier = draft.tier;
    }
    return edits;
  }

  /** Whether this tab's edits differ from what the server last stored. Only Basics asks:
   *  Access sends its request on every Save, as it always has. */
  function settingsChanged(): boolean {
    const stored = storedBody(data);
    return Object.entries(ownEdits()).some(
      ([key, value]) => stored[key as keyof typeof stored] !== value,
    );
  }

  /** One field edited: kept in the draft, and a "Settings saved." line from the last Save
   *  goes, because it no longer describes what is on screen. */
  function edit(patch: Draft) {
    setDraft((current) => ({...current, ...patch}));
    if (mutation.isSuccess) mutation.reset();
  }

  // One Save per tab, and everything on the tab takes effect on it (#478). On Basics that
  // can be two requests, because the moderation policy has its own endpoint: the settings
  // request when a settings field changed (or when nothing did, so the Save still answers
  // "already up to date"), then the policy request when the checkbox differs from what is
  // stored. A refused settings request stops the Save before the policy request is sent.
  const mutation = useMutation({
    mutationFn: async (): Promise<{changed: boolean; asked?: boolean}> => {
      const current = queryClient.getQueryData<Workspace>(workspaceOptions.queryKey);
      const storedStrict = current ? current.moderationPolicy.mode === 'moderate' : null;
      const policyChanged = tab === 'basics' && strictModeration !== null
        && storedStrict !== null && strictModeration !== storedStrict;
      const channelsChanged = tab === 'basics' && draft.reminderChannels !== undefined
        && draft.reminderChannels !== data.conversation.reminderChannels;
      const closedChanged = tab === 'basics' && draft.newStatementsClosed !== undefined
        && draft.newStatementsClosed !== data.conversation.newStatementsClosed;
      const sendSettings = canEdit
        && (tab !== 'basics' || settingsChanged() || !(policyChanged || channelsChanged || closedChanged));
      let changed = false;
      let settingsReceiptChanged: boolean | null = null;
      if (sendSettings) {
        // What the server holds now, not what this page loaded: another tab, another
        // organizer, or a copy older than the cache's staleTime may have changed it since.
        const fresh = await queryClient.fetchQuery({...options, staleTime: 0});
        const edits = ownEdits();
        // The question before Save was decided from this page's copy. If the server's
        // answer now calls for a question that was not asked -- somebody joined or was
        // invited since, or the round started, which has its own question -- nothing is
        // sent: the fresh answer is on the page (the read just put it in the cache) and the
        // question opens. Continue then saves.
        if (tab === 'access' && draft.admission !== undefined) {
          const wouldAsk = admissionOf(fresh.conversation) !== draft.admission
            && draft.admission !== 'anyone' && fresh.accessChange.peopleAffected;
          const question = fresh.accessChange.roundStarted ? 'started' : 'plain';
          if (wouldAsk && answered.current !== question) return {changed: false, asked: true};
        }
        const receipt = await putAdminSettings(conversationId, {
          ...storedBody(fresh), ...edits,
        }, csrfToken);
        queryClient.setQueryData<Settings>(options.queryKey, receipt.settings);
        // The saved fields leave the draft, so they show what the server stored (it clears
        // the eligibility pair when the invitation list is chosen) -- unless they were
        // edited again while the request was on its way.
        const sent = {...draft};
        setDraft((current) => {
          const next = {...current};
          for (const field of ownFields) if (next[field] === sent[field]) delete next[field];
          return next;
        });
        // The title is in the frame's breadcrumb and document title, both built from the
        // lifecycle DTO.
        void queryClient.invalidateQueries({queryKey: adminLifecycleQuery(conversationId).queryKey});
        changed = receipt.changed;
        settingsReceiptChanged = receipt.changed;
      }
      if (channelsChanged && draft.reminderChannels !== undefined) {
        // Its own endpoint, like the moderation policy: the settings request takes a fixed
        // key set. A refusal is said beside Save.
        const sentChannels = draft.reminderChannels;
        const receipt = await putAdminReminderChannels(
          conversationId, {channels: sentChannels}, csrfToken,
        );
        queryClient.setQueryData<Settings>(options.queryKey, receipt.settings);
        setDraft((current) => {
          const next = {...current};
          if (next.reminderChannels === sentChannels) delete next.reminderChannels;
          return next;
        });
        changed = changed || receipt.changed;
      }
      if (closedChanged && draft.newStatementsClosed !== undefined) {
        // Its own endpoint too (#304 part a). A refusal is said beside Save.
        const sentClosed = draft.newStatementsClosed;
        const receipt = await putAdminNewStatements(
          conversationId, {closed: sentClosed}, csrfToken,
        );
        queryClient.setQueryData<Settings>(options.queryKey, receipt.settings);
        setDraft((current) => {
          const next = {...current};
          if (next.newStatementsClosed === sentClosed) delete next.newStatementsClosed;
          return next;
        });
        changed = changed || receipt.changed;
      }
      if (policyChanged) {
        let receipt;
        try {
          receipt = await putAdminStatementModerationPolicy(
            conversationId, {mode: strictModeration ? 'moderate' : 'auto_approve'}, csrfToken,
          );
        } catch (failure) {
          throw new PolicySaveError(failure, settingsReceiptChanged);
        }
        // The receipt carries the workspace, so the checkbox and the statements list never
        // disagree; the checkbox goes back to showing what is stored.
        queryClient.setQueryData<Workspace>(workspaceOptions.queryKey, receipt.workspace);
        setDraft((current) => {
          const next = {...current};
          delete next.strictModeration;
          return next;
        });
        changed = changed || receipt.changed;
      }
      return {changed};
    },
    onSuccess: (result) => {
      if (result.asked) setConfirming(true);
    },
    onError: (error) => refreshPoliciesAfterRefusal(queryClient, error),
  });

  // Narrowing is measured against what the server last told us, not against the first
  // render: after a save the stored answers are the new baseline. Every move to a different
  // gated answer counts, not only anyone -> gated: invitation list -> voucher, and the
  // legacy `unset` row -> a real gate, both take access away from people who have it today.
  // Only a move *to* "anyone" widens. The admission answer is the only thing that can take
  // access away: Announce decides whether the overview lists the consultation, never who
  // gets in, so unticking it asks nothing.
  // Asked on Access only: Basics does not show the answer and never sends an edit of it.
  // And only when somebody can lose access: someone joined, or an invitation is stored
  // (`accessChange.peopleAffected`); with nobody there the Save goes through unasked.
  const narrowing = tab === 'access' && stored !== admission && admission !== 'anyone'
    && data.accessChange.peopleAffected;
  // The admission answer may change at any stage (owner Q134: a warning, not a ban). Once
  // the round has started the question says so.
  const confirmQuestion = data.accessChange.roundStarted
    ? msg('admin-access-started-confirm') : msg('admin-access-narrowing-confirm');

  // A refused policy request is said on the status line; everything else below is about
  // the settings request.
  const policyFailure = mutation.error instanceof PolicySaveError ? mutation.error : null;
  const settingsError = policyFailure ? null : mutation.error;
  const fields = refusedFields(msg, settingsError);
  const fieldMessages = Object.values(fields).flat();
  // The admission radio group answers both wire fields, so a refusal of either is shown
  // once, under the group, and linked from every live choice in it.
  const admissionMessages = [...(fields.gated ?? []), ...(fields.gatingType ?? [])];
  const admissionInvalid = admissionMessages.length
    ? {'aria-invalid': true, 'aria-describedby': `${ids}-gated-error`}
    : {};
  // A refusal that names no field is said beside Save, in the server's words: also the 409
  // `access_settings_locked`, which today only a switch out of Practice on Basics can get
  // (a practice consultation whose round has started stays one, Q117).
  const generalError = policyFailure ? policyErrorMessage(msg, policyFailure.failure)
    : settingsError instanceof ApiContractError
      ? (fieldMessages.length ? null : settingsError.message)
      : settingsError ? msg('adminconv-command-failed') : null;

  // The organizer picked wiki-based access and no policy is stored or chosen yet: the picker
  // starts on canivote's default policy, labelled with its title. `draft.eligibilityEventId`
  // is undefined until a policy -- or "No eligibility check", which is '' -- is chosen in
  // this visit, so a choice of none is never overridden; a stored policy never is either.
  // Applied when canivote's list is there, which may be after the radio was picked, and
  // only when the list carries that policy. Not while the question before Save is open:
  // what Continue saves is what was on the page when Save was pressed.
  const wantsDefaultPolicy = tab === 'access' && canEdit && draft.admission === 'wiki_based'
    && draft.eligibilityEventId === undefined && data.eligibility.eventId === ''
    && !confirming;
  const {data: policyList} = useQuery({...adminEligibilityPoliciesQuery(), enabled: wantsDefaultPolicy});
  const defaultPolicy = wantsDefaultPolicy && policyList?.available
    ? policyList.policies.find((policy) => policy.id === DEFAULT_POLICY_ID) ?? null : null;
  useEffect(() => {
    if (!defaultPolicy) return;
    setDraft((current) => (
      current.admission === 'wiki_based' && current.eligibilityEventId === undefined
        ? {...current, eligibilityEventId: defaultPolicy.id, eligibilityLabel: defaultPolicy.title}
        : current
    ));
  }, [defaultPolicy, setDraft]);

  // The question takes focus when it opens; when it closes, by Cancel or by Continue, the
  // buttons that held focus are gone, so focus goes back to the Save button.
  useEffect(() => {
    if (confirming) confirmRef.current?.focus();
    else if (wasConfirming.current) saveRef.current?.focus();
    wasConfirming.current = confirming;
  }, [confirming]);
  // The question is about a change that is on screen: put the widest answer back and it has
  // nothing left to ask about, so it goes away with the narrowing it was asking about.
  useEffect(() => {
    if (!narrowing) setConfirming(false);
  }, [narrowing]);
  // Keyed on the attempt, not on the message count, so a second refusal naming the same
  // number of fields still moves focus to the summary.
  useEffect(() => {
    if (fieldMessages.length) summaryRef.current?.focus();
  }, [mutation.failureCount, fieldMessages.length]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Widening saves at once; narrowing asks once, inside the page, keeping every input.
    if (narrowing && !confirming) {
      setConfirming(true);
      return;
    }
    answered.current = narrowing && confirming
      ? (data.accessChange.roundStarted ? 'started' : 'plain') : null;
    setConfirming(false);
    mutation.mutate();
  }

  /** `aria-invalid` plus the link to the message, for a field the server refused. */
  function invalid(field: string) {
    return fields[field]
      ? {'aria-invalid': true, 'aria-describedby': `${ids}-${field}-error`} : {};
  }

  function FieldError({field}: {field: string}) {
    const messages = fields[field];
    if (!messages) return null;
    return <p className="access-field-error" id={`${ids}-${field}-error`}>{messages.join(' ')}</p>;
  }

  // The Practice switch is shown only to a site admin, and not once the round has started:
  // both are the server's `capabilities.switchDemo`.
  const canSwitchPractice = !gated && canSwitchDemo;
  const practiceSection = practice || canSwitchPractice;
  // One Save per tab, shown only to a role that may edit the settings (strict moderation
  // included): a moderator sees every answer as text and has nothing to save.
  const canSave = canEdit;
  // A policy is checked only under wiki-based access (owner, 2026-12-02, answer 2b), and the
  // server clears the eligibility pair on any other save (`services/admin_settings.py`). A
  // field the save would empty is not shown, so the picker shows only while wiki-based is
  // the chosen answer.
  const eligibilityShown = admission === 'wiki_based';
  // Announce (owner B5-3): offered on a restricted consultation only, to a role that can
  // save it. An open consultation is in the overview anyway, and a practice item is never
  // gated. A moderator has no Save and is shown no control.
  const announceShown = tab === 'access' && canEdit && gated && !practice;
  const announce = draft.announce ?? (data.conversation.gated && data.conversation.announce);
  const selectedTier = data.recommendations.tiers.find((option) => option.key === tier);
  // What is not built yet, said last on the page (see `AdminComing`).
  const coming = tab === 'basics' || practice ? [] : [
    ...(gated ? [COMING_VISIBILITY, COMING_REVEAL] : []),
  ];
  // A partial save -- the settings went through, the moderation policy did not -- says
  // both outcomes on the one status line.
  const saved = mutation.data ? (mutation.data.asked ? null : mutation.data.changed)
    : policyFailure ? policyFailure.settingsChanged : null;

  return (
    <AdminSettingsFrame
      conversationId={conversationId}
      gatingType={data.conversation.gatingType}
      lifecycle={lifecycle}
      tab={tab}
    >
        <form className="settings-form" onSubmit={submit}>
          {fieldMessages.length > 0 && <div className="access-summary" role="alert" tabIndex={-1} ref={summaryRef}>
            <ul>{Object.entries(fields).map(([field, messages]) => (
              <li key={field}>{messages.join(' ')}</li>
            ))}</ul>
          </div>}
          {tab === 'basics' ? <>
            <section aria-labelledby="settings-description">
              <h2 id="settings-description">{msg('admin-settings-description')}</h2>
              {canEdit ? <>
                <label>{msg('admin-label-title')}<input value={title} maxLength={255} required {...invalid('title')} onChange={(event) => edit({title: event.target.value})} /></label>
                <FieldError field="title" />
                {/* Optional (#688): mails and reminders use the full title when it is empty. */}
                <label>{msg('admin-label-short-title')}<input value={shortTitle} maxLength={40} {...invalid('shortTitle')} aria-describedby={[`${ids}-short-title-help`, ...(fields.shortTitle ? [`${ids}-shortTitle-error`] : [])].join(' ')} onChange={(event) => edit({shortTitle: event.target.value})} /></label>
                <p className="settings-hint" id={`${ids}-short-title-help`}>{msg('admin-short-title-help')}</p>
                <FieldError field="shortTitle" />
                <MarkdownTextEditor label={msg('admin-label-intro-markdown')} value={introMarkdown} rows={7} onChange={(markdown) => edit({introMarkdown: markdown})} />
                <MarkdownTextEditor label={msg('admin-label-outro-markdown')} value={outroMarkdown} rows={5} onChange={(markdown) => edit({outroMarkdown: markdown})} />
              </> : <>
                <SettingValue label={msg('admin-label-title')} value={data.conversation.title} />
                {data.conversation.shortTitle && <SettingValue label={msg('admin-label-short-title')} value={data.conversation.shortTitle} />}
                <SettingHtml label={msg('admin-label-intro-markdown')} html={data.conversation.introHtml} className="intro-text" />
                <SettingHtml label={msg('admin-label-outro-markdown')} html={data.conversation.outroHtml} className="outro-text" />
              </>}
              <ConsultationSetup options={data.conversation.wikiOptions} disabled={!canEdit}
                wikiLocked={data.conversation.homeWikiLocked ?? false} value={{...data.conversation, ...draft}} onChange={edit} />
              {canEdit && <ExportConfiguration conversationId={conversationId} />}
              {/* Admin-written texts meant for publication are CC0, like participants'
                  contributions; the deed link is built as on the join screen. */}
              <p className="settings-hint" dangerouslySetInnerHTML={richHtml(msg('admin-settings-basics-licence', '<a href="https://creativecommons.org/publicdomain/zero/1.0/" target="_blank" rel="noopener">' + `${escapeHtml(msg('accept-licence-link'))}<span class="sr-only"> ${escapeHtml(msg('common-opens-in-new-tab'))}</span></a>`))} />
            </section>
            <section aria-labelledby="settings-guidance">
              <h2 id="settings-guidance">{msg('adminconv-label-tier')}</h2>
              {canEdit ? <fieldset aria-labelledby="settings-guidance">{data.recommendations.tiers.map((option) => (
                <label className="settings-tier" key={option.key}>
                  <input type="radio" name="tier" value={option.key} checked={tier === option.key} onChange={() => edit({tier: option.key})} />
                  <strong>{option.label}</strong>
                  <span>{Object.values(option.quantities).join(' · ')}</span>
                </label>
              ))}</fieldset> : <p className="access-answer-value settings-value">{selectedTier?.label ?? tier}</p>}
            </section>
            {/* The Practice Environment section: the fixed answer a practice item has, and the
                switch that moves one in or out of it. Nothing at all when neither applies, so
                there is no heading without content under it. The switch is not offered once
                the round has started. */}
            {practiceSection && <section aria-labelledby="settings-practice">
              <h2 id="settings-practice">{msg('admin-access-practice')}</h2>
              {practice && <div className="access-answer" role="group" aria-labelledby={`${ids}-practice-legend`}>
                {/* One fixed answer, stored by the server whatever is sent, so it is stated
                    rather than offered: a gate here would only be refused. */}
                <p className="access-answer-legend" id={`${ids}-practice-legend`}>{msg('admin-access-admission-legend')}</p>
                <p className="access-answer-value">{msg('admin-access-admission-practice')}</p>
              </div>}
              {canSwitchPractice && <label>{msg('admin-label-access')}<select value={accessPolicy} onChange={(event) => edit({accessPolicy: event.target.value as Policy})}>
                <option value="public">{msg('admin-common-policy-open')}</option><option value="demo">{msg('admin-common-policy-practice')}</option>
              </select></label>}
              {/* Once the round has started a practice item cannot become real (Q117); a site
                  admin is offered a real duplicate instead (#408, owner 2026-12-09). */}
              {practice && data.accessChange.roundStarted && data.capabilities.duplicate && <p className="settings-hint">
                {msg('admin-duplicate-practice-locked')}{' '}
                <InternalLink href={`/site-admin?duplicate=${conversationId}&real=1`}>{msg('admin-duplicate-as-real')}</InternalLink>
              </p>}
            </section>}
            <ApprovalSection conversationId={conversationId} canEdit={canEdit}
              strict={strictModeration} onChange={(strict) => edit({strictModeration: strict})}
              closed={newStatementsClosed}
              onClosedChange={(closed) => edit({newStatementsClosed: closed})} />
            <section aria-labelledby="settings-transparency">
              <h2 id="settings-transparency">{msg('admin-log-transparency')}</h2>
              <p>{msg('admin-log-publication')}</p>
              <InternalLink href={`/c/${lifecycle.conversation.slug}/log`}>{msg('conv-moderation-log')}</InternalLink>
            </section>
            <RemindersSection canEdit={canEdit} value={reminderChannels}
              onChange={(channels) => edit({reminderChannels: channels})} />
          </> : <section aria-label={msg('admin-access-heading')}>
            {/* A practice item has no admission choice: the server stores one fixed answer
                whatever is sent, and the Practice Environment section on Basics states it.
                It is never wiki-based, so the eligibility fields do not show either. */}
            {!practice && (!canEdit ? <div className="access-answer">
              <p className="access-answer-legend">{msg('admin-access-admission-legend')}</p>
              <p className="access-answer-value">{admissionLabel(msg, stored)}</p>
            </div> : <fieldset className="access-choices">
              <legend>{msg('admin-access-admission-legend')}</legend>
              <label className="access-choice">
                <input type="radio" name="admission" value="anyone" checked={admission === 'anyone'} {...admissionInvalid} onChange={() => edit({admission: 'anyone'})} />
                <span>{msg('admin-access-admission-anyone')}</span>
              </label>
              <label className="access-choice">
                <input type="radio" name="admission" value="invite_only" checked={admission === 'invite_only'} {...admissionInvalid} onChange={() => edit({admission: 'invite_only'})} />
                <span>{msg('admin-access-admission-invited')}</span>
              </label>
              <label className="access-choice">
                <input type="radio" name="admission" value="voucher" checked={admission === 'voucher'} {...admissionInvalid} onChange={() => edit({admission: 'voucher'})} />
                <span>{msg('admin-access-admission-voucher')}</span>
              </label>
              <label className="access-choice">
                <input type="radio" name="admission" value="wiki_based" checked={admission === 'wiki_based'} {...admissionInvalid} onChange={() => edit({admission: 'wiki_based'})} />
                <span>{msg('admin-access-admission-wiki')}</span>
              </label>
            </fieldset>)}
            {admissionMessages.length > 0 &&<p className="access-field-error" id={`${ids}-gated-error`}>{admissionMessages.join(' ')}</p>}
            {/* The policy is chosen from canivote's list, never typed (#530). */}
            {eligibilityShown && (canEdit
              ? <EligibilityPolicyField
                value={{eventId: eligibilityEventId, label: eligibilityLabel}}
                errors={{eventId: fields.eligibilityEventId, label: fields.eligibilityLabel}}
                onChange={(next) => edit({eligibilityEventId: next.eventId, eligibilityLabel: next.label})} />
              : <EligibilityPolicyValue eventId={data.eligibility.eventId}
                label={data.eligibility.label} policy={data.eligibility.policy} />)}
            {announceShown && <>
              <label className="checkbox-label">
                <input type="checkbox" name="announce" value="1" checked={announce}
                  aria-describedby={`${ids}-announce-hint`}
                  onChange={(event) => edit({announce: event.target.checked})} />
                {msg('admin-access-announce-label')}
              </label>
              <p className="settings-hint" id={`${ids}-announce-hint`}>{msg('admin-access-announce-hint')}</p>
            </>}
          </section>}
          {/* One Save, at the bottom of the tab, with one status line beside it. */}
          {canSave && <footer>
            {confirming ? <div className="access-confirm" role="group" aria-labelledby={`${ids}-confirm`} tabIndex={-1} ref={confirmRef}>
              <p id={`${ids}-confirm`}>{confirmQuestion}</p>
              <button type="submit" className="admin-button admin-button--primary" disabled={mutation.isPending}>{msg('admin-access-narrowing-continue')}</button>
              <button type="button" className="admin-button" onClick={() => setConfirming(false)}>{msg('common-cancel')}</button>
            </div> : <button type="submit" className="admin-button admin-button--primary" disabled={mutation.isPending} ref={saveRef}>
              {mutation.isPending ? msg('admin-saving') : msg('admin-save')}
            </button>}
            {/* Always mounted, so the region exists before its first message; keyed on the
                attempt, so a second identical "Settings saved." is a new line, read again. */}
            <div className="settings-status" role="status">
              {saved !== null && <p key={mutation.submittedAt}>{saved ? msg('admin-settings-saved') : msg('admin-settings-unchanged')}</p>}
            </div>
            {generalError && <p role="alert">{generalError}</p>}
          </footer>}
        </form>
        {coming.map((line) => <AdminComing key={line.what} {...line} />)}
    </AdminSettingsFrame>
  );
}
