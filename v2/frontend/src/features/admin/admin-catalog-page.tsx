import {Suspense, useCallback, useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';
import {useLocation, useNavigate} from 'react-router-dom';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {
  adminCatalogQuery,
  adminSettingsQuery,
  postAdminConversation,
  postGlobalAdminGrant,
  putGlobalAdmin,
} from '../../api/queries';
import {LabelManager, LabelPicker} from './admin-label-controls';
import {ConsultationLabels, useLabelFilter} from './consultation-labels';
import {DashboardCodeUse, DashboardDetails, DashboardListing} from './admin-dashboard-details';
import {OrganizerRequests} from './organizer-requests';
import {useRowFocus} from './admin-row-focus';
import {AdminReminderTest} from './admin-reminder-test';
import {SiteTasks} from './admin-tasks';
import {AdminShell} from './admin-shell';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {InternalLink} from '../../internal-link';
import {ImportConfiguration} from './round-configuration';
import {ConsultationSetup, setupFields} from './consultation-setup';
import {useLocale, useMessage, type Message} from '../../i18n/messages';
import {accessKindLabel, refusedFields} from '../../i18n/server-labels';
import {MarkdownTextEditor} from './lazy-markdown-text-editor';

type Catalog = components['schemas']['AdminCatalog'];
type CreateRequest = components['schemas']['AdminConversationCreateRequest'];
type Row = Catalog['conversations'][number];
type Duplicate = components['schemas']['AdminConversationDuplicate'];
/** The duplicate being prepared (#408): what the request sends, plus the source's title,
 *  which only the form needs. */
type DuplicateDraft = Duplicate & {sourceTitle: string};
/** Which of the source's statements the copy re-creates (#408, owner 2026-12-20); the
 *  first is the default. */
const duplicateStatementChoices = [
  ['none', 'admin-duplicate-statements-none'],
  ['seeds', 'admin-duplicate-statements-seeds'],
  ['approved', 'admin-duplicate-statements-approved'],
  ['featured', 'admin-duplicate-statements-featured'],
] as const satisfies readonly (readonly [Duplicate['seedStatements'], string])[];

const emptyConversation: Omit<CreateRequest, 'homeWiki' | 'homeLanguage'> = {
  slug: '', title: '', introMarkdown: '', outroMarkdown: '', accessPolicy: 'public',
  phaseRoute: '', eligibilityEventId: '', eligibilityLabel: '', polisId: null,
};

/** The server's own status word, in the console's wording. `closed` and `archived` are two
 *  different things and the table has to say which one it is. */
function statusLabel(msg: Message, status: Row['status']): string {
  switch (status) {
    case 'active': return msg('admin-status-active');
    case 'paused': return msg('admin-status-paused');
    case 'closed': return msg('admin-status-closed');
    case 'archived': return msg('admin-status-archived');
  }
}

function errorMessage(error: Error | null) {
  if (!error) return null;
  return error instanceof ApiContractError ? error.message : null;
}

/** The server's refusals of a site admin change, in the console's own keyed words rather
 *  than the server's English. Nothing was changed when any of these comes back. */
function siteAdminRefusal(msg: Message, error: Error): string | null {
  if (!(error instanceof ApiContractError)) return null;
  switch (error.code) {
    case 'own_site_admin_protected': return msg('admin-site-own-protected');
    case 'configured_site_admin_protected': return msg('admin-site-configured-protected');
    case 'already_configured_site_admin': return msg('admin-site-already-configured');
    default: return null;
  }
}

/** One row: title, who gets in, where it stands, and the three ways into it. */
function ConversationRow({conversation, onDuplicate, onLeave, catalog, csrfToken, filter}: {
  conversation: Row; onDuplicate: (row: Row) => void; onLeave: (id: number) => void;
  catalog: Catalog; csrfToken: string; filter: (key: string) => void;
}) {
  const msg = useMessage();
  return (
    <tr className="consultation-row" data-row-id={conversation.id}>
      <td>
        <InternalLink href={conversation.links.participant}>{conversation.title}</InternalLink>
        <ConsultationLabels row={conversation} filter={filter} />
        <DashboardDetails row={conversation} />
      </td>
      <td>
        {accessKindLabel(msg, conversation.accessPolicy, conversation.gatingType)}
        <DashboardCodeUse usage={conversation.dashboard.codeUse} />
      </td>
      {/* The status is a word, not a badge: plain text in the spec's words. */}
      <td>{statusLabel(msg, conversation.status)}</td>
      <td>
        <LabelPicker row={conversation} catalog={catalog} csrfToken={csrfToken} />
        <InternalLink href={conversation.links.manage} className="admin-row__link">
          {msg('admin-btn-manage')}
        </InternalLink>
        {' '}
        {/* The settings page hangs off the manage path the server itself builds
            (`_admin_client_link` in app.py), so the link is derived from that link
            rather than from a second copy of the admin route table here. */}
        <InternalLink href={`${conversation.links.manage}/settings`} className="admin-row__link">
          {msg('admin-overview-card-settings')}
        </InternalLink>
        {' '}
        {/* Duplicate (#408) opens New consultation below, filled from this one. */}
        <button type="button" className="admin-row__text-button" onClick={() => onDuplicate(conversation)}>
          {msg('admin-btn-duplicate')}<span className="sr-only">{` — ${conversation.title}`}</span>
        </button>
        <DashboardListing row={conversation} csrfToken={csrfToken} onLeave={onLeave} />
      </td>
    </tr>
  );
}

/** The column names every table of consultations on this page shares, so a cell in a
 *  group is named the same way as one in the main table. */
function ColumnHeads() {
  const msg = useMessage();
  return (
    <thead><tr><th>{msg('admin-th-title')}</th><th>{msg('admin-th-policy')}</th><th>{msg('admin-th-status')}</th><th>{msg('admin-th-actions')}</th></tr></thead>
  );
}

/**
 * A group of rows under the table, closed by default and never remembered.
 *
 * What is in the Practice Environment is not a consultation (#472), so it is not listed
 * among the consultations: it goes here instead, under its own name. A practice item that
 * is also archived or closed is still a practice item first -- the space it sits in is the
 * fact that decides where it belongs, not how far it got.
 */
function Group({label, count, listRef, children}: {
  label: string; count: number; listRef: Ref<HTMLTableSectionElement>; children: ReactNode;
}) {
  return (
    <details className="admin-group">
      <summary>{label}{' '}<span className="admin-count">({count})</span></summary>
      <div className="admin-table-wrap">
        <table className="admin-table consultation-table">
          <ColumnHeads />
          <tbody ref={listRef}>{children}</tbody>
        </table>
      </div>
    </details>
  );
}

/** The caller's own row in the site admin list comes marked `self` by the server (matched
 *  by participant id, as its own guard is) and offers no Remove: a site admin cannot remove
 *  their own site admin access (owner, 2026-10-09; the server refuses it too,
 *  `own_site_admin_protected`). */
export function AdminCatalogPage({csrfToken}: {csrfToken: string}) {
  const msg = useMessage();
  const navigate = useNavigate();
  const options = adminCatalogQuery();
  const {data} = useSuspenseQuery(options);
  const queryClient = useQueryClient();
  const locale = useLocale();
  const defaults = {
    ...emptyConversation,
    homeWiki: 'metawiki', homeLanguage: locale === 'qqx' ? 'en' : locale,
  };
  const [draft, setDraft] = useState<CreateRequest>({
    ...defaults,
    phaseRoute: data.phaseRoutes[0]?.key ?? '',
  });
  // The form as the page last filled it from nothing or from a request: anything else is work
  // that "Review and create" must not replace without asking.
  const untouched = useRef(draft);
  const proposal = data.organizerRequests?.find((row) =>
    row.id === draft.approval?.requestId && row.status === 'pending');
  const [username, setUsername] = useState('');
  const [newOpen, setNewOpen] = useState(false);
  const [adminsOpen, setAdminsOpen] = useState(false);
  // Each form's refusal is said at the form; the toast is for the row action (remove).
  const [createError, setCreateError] = useState<string | null>(null);
  const [grantError, setGrantError] = useState<string | null>(null);
  // A consultation deleted from its Overview lands here, with its title to name in the toast.
  const location = useLocation();
  const deletedTitle = (location.state as {deletedTitle?: string} | null)?.deletedTitle;
  const [toast, setToast] = useState<LegacyToastMessage | null>(() => deletedTitle === undefined ? null : {
    id: Date.now(), category: 'success', message: msg('adminconv-deleted', deletedTitle),
  });
  useEffect(() => {
    // Taken off the history entry once read, so a reload does not say it again.
    if (deletedTitle !== undefined) navigate({search: location.search}, {replace: true, state: null});
  }, [deletedTitle, location.search, navigate]);
  const dismissToast = useCallback(() => setToast(null), []);
  const grantErrorId = useId();
  const [duplicate, setDuplicate] = useState<DuplicateDraft | null>(null);
  // Set when a duplicate was created but some statements were not: said at the (cleared)
  // form with a link to the copy, instead of leaving the page.
  const [createdLink, setCreatedLink] = useState<string | null>(null);
  const newFormRef = useRef<HTMLDetailsElement>(null);
  // Not useSearchParams: it brings a third-party polyfill URL into the bundle.
  const searchParams = new URLSearchParams(location.search);

  function replaceCatalog(catalog: Catalog) {
    queryClient.setQueryData<Catalog>(options.queryKey, catalog);
  }

  const creation = useMutation({
    mutationFn: () => postAdminConversation(duplicate ? {...draft, duplicate: {
      sourceId: duplicate.sourceId, seedStatements: duplicate.seedStatements,
      roles: duplicate.roles,
    }} : draft, csrfToken),
    onSuccess: (result) => {
      const failed = result.duplicate?.seedStatements?.failed ?? result.importedSeeds?.failed ?? 0;
      if (failed > 0) {
        // The copy exists: the form is cleared, so a second Create cannot send it again,
        // and the list shows the new row.
        resetNewForm();
        setCreatedLink(result.links.manage);
        setCreateError(msg('admin-duplicate-seed-failed', failed));
        void queryClient.invalidateQueries({queryKey: options.queryKey});
        return;
      }
      void queryClient.invalidateQueries({queryKey: options.queryKey});
      navigate(result.links.manage);
    },
    onError: (error: Error) => {
      // A refused field is said in the reader's language, at the field and in the alert
      // line; the server's own message is only for a refusal no field explains.
      const said = Object.values(refusedFields(msg, error)).flat();
      setCreateError(said.length ? said.join(' ')
        : errorMessage(error) ?? msg('adminconv-command-failed'));
    },
  });
  const grant = useMutation({
    mutationFn: () => postGlobalAdminGrant({username}, csrfToken),
    onSuccess: (result) => {
      replaceCatalog(result.catalog);
      setUsername('');
      setGrantError(null);
    },
    onError: (error: Error) => {
      // Said at the field, which keeps what was typed so one letter can be corrected. The
      // server's own refusal for a name nobody has signed in with is keyed, worded exactly
      // as it always has been (#479, default f).
      setGrantError(error instanceof ApiContractError && error.code === 'participant_not_found'
        ? msg('admin-site-grant-not-found', username)
        : siteAdminRefusal(msg, error) ?? errorMessage(error) ?? msg('adminconv-command-failed'));
    },
  });
  const membership = useMutation({
    mutationFn: ({participantId, granted}: {participantId: number; granted: boolean}) => (
      putGlobalAdmin(participantId, {granted}, csrfToken)
    ),
    onSuccess: (result) => {
      replaceCatalog(result.catalog);
    },
    onError: (error: Error) => setToast({
      id: Date.now(),
      category: 'error',
      message: siteAdminRefusal(msg, error) ?? errorMessage(error) ?? msg('adminconv-command-failed'),
    }),
  });

  /** Whether the New consultation form may be replaced: asks first if someone changed it. */
  function mayReplaceForm(question: string) {
    return JSON.stringify(draft) === JSON.stringify(untouched.current) || globalThis.confirm(question);
  }

  /** Fill New consultation from a source (#408): its texts, access and route; a new slug is
   *  the site admin's to give. The title is the source's with "copy" added, still editable.
   *  `real` is the practice-to-real offer from Settings: the copy is open, and the practice
   *  consultation stays as it is next to it (owner, 2026-12-20). */
  async function startDuplicate(row: Row, real = false) {
    if (!mayReplaceForm(msg('admin-new-replace-confirm'))) return;
    setCreateError(null);
    setCreatedLink(null);
    let settings;
    try {
      settings = await queryClient.fetchQuery(adminSettingsQuery(row.id));
    } catch (error) {
      // Said at the New consultation form, opened for it.
      setNewOpen(true);
      setCreateError(errorMessage(error as Error) ?? msg('adminconv-command-failed'));
      return;
    }
    const source = settings.conversation;
    const practice = source.accessPolicy === 'demo';
    untouched.current = {
      ...defaults,
      ...setupFields(source),
      title: msg('admin-duplicate-title', source.title), introMarkdown: source.introMarkdown, outroMarkdown: source.outroMarkdown,
      accessPolicy: real && practice ? 'public' : source.accessPolicy,
      phaseRoute: source.phaseRoute,
    };
    setDraft(untouched.current);
    setDuplicate({
      sourceId: row.id, sourceTitle: source.title,
      seedStatements: 'none', roles: false,
    });
    setCreateError(null);
    setCreatedLink(null);
    setNewOpen(true);
    newFormRef.current?.scrollIntoView({block: 'start'});
  }

  function resetNewForm() {
    setDuplicate(null);
    untouched.current = {...defaults, phaseRoute: data.phaseRoutes[0]?.key ?? ''};
    setDraft(untouched.current);
  }

  function cancelDuplicate() {
    resetNewForm();
    setCreateError(null);
    setCreatedLink(null);
  }

  // Settings' practice-to-real offer links here with `?duplicate=<id>&real=1` (#408).
  const requested = Number(searchParams.get('duplicate'));
  const requestedReal = searchParams.get('real') === '1';
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !requested) return;
    started.current = true;
    // Taken off the address once read, so Back or a reload does not start it again.
    navigate({search: ''}, {replace: true});
    const row = data.conversations.find((item) => item.id === requested);
    if (!row) {
      setNewOpen(true);
      setCreateError(msg('adminconv-command-failed'));
      return;
    }
    void startDuplicate(row, requestedReal);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, for the link it came from
  }, [requested, requestedReal, data.conversations]);

  function submitConversation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Cleared first, so a second refusal puts the alert back and it is announced again.
    setCreateError(null);
    setCreatedLink(null);
    creation.mutate();
  }

  function submitGrant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    grant.mutate();
  }

  const {filtered, filter, bar} = useLabelFilter(data.conversations, data.labels);
  const renderRow = (conversation: Row) => <ConversationRow key={conversation.id} conversation={conversation}
    catalog={data} csrfToken={csrfToken} filter={filter} onDuplicate={(row) => { void startDuplicate(row); }}
    onLeave={(id) => { for (const table of tables) table.rowRemoved(id); }} />;
  const hidden = filtered.filter((row) => row.dashboard.listing === 'hidden');
  // Stable sort preserves newest-first within each part of the list.
  const visible = filtered.filter((row) => row.dashboard.listing !== 'hidden')
    .sort((a, b) => Number(b.dashboard.listing === 'following') - Number(a.dashboard.listing === 'following'));
  const practice = visible.filter((row) => row.accessPolicy === 'demo');
  const archived = visible.filter(
    (row) => row.accessPolicy !== 'demo' && row.status === 'archived',
  );
  const adminCount = data.configuredAdmins.length + data.globalAdmins.length;
  const consultations = visible.filter(
    (row) => row.accessPolicy !== 'demo' && row.status !== 'archived',
  );

  // Hiding or restoring a consultation moves its row to another table. Focus goes to the next
  // row of the table it left, and to the heading when that table is empty.
  const tables = [
    useRowFocus<HTMLTableSectionElement>(consultations.map((row) => row.id)),
    useRowFocus<HTMLTableSectionElement>(practice.map((row) => row.id)),
    useRowFocus<HTMLTableSectionElement>(archived.map((row) => row.id)),
    useRowFocus<HTMLTableSectionElement>(hidden.map((row) => row.id)),
  ] as const;

  return (
    <AdminShell
      site={msg('admin-site-dashboard')}
      title={`${msg('admin-site-dashboard')} — Proto`}
      toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
    >
      <div className="admin-page">
        <h1>{msg('admin-site-dashboard')}</h1>
        <SiteTasks catalog={data} />

        <h2 id="admin-convs-heading" tabIndex={-1}
          ref={(heading) => { for (const {emptyRef} of tables) emptyRef.current = heading; }}>{msg('admin-convs-heading')}</h2>
        {data.conversations.some((row) => row.dashboard.listing !== null) &&
          <p className="admin-note">{msg('admin-dashboard-list-hint')}</p>}
        {bar}
        {(!bar || consultations.length > 0) && <div className="admin-table-wrap">
          <table className="admin-table consultation-table" aria-labelledby="admin-convs-heading">
            <ColumnHeads />
            <tbody ref={tables[0].listRef}>{consultations.map(renderRow)}</tbody>
          </table>
        </div>}

        {practice.length > 0 && <Group label={msg('base-mode-demo')} count={practice.length} listRef={tables[1].listRef}>
          {practice.map(renderRow)}
        </Group>}

        {archived.length > 0 && <Group label={msg('admin-site-group-other')} count={archived.length} listRef={tables[2].listRef}>
          {archived.map(renderRow)}
        </Group>}

        {hidden.length > 0 && <Group label={msg('admin-dashboard-hidden')} count={hidden.length} listRef={tables[3].listRef}>
          {hidden.map(renderRow)}
        </Group>}

        <OrganizerRequests rows={data.organizerRequests ?? []} csrfToken={csrfToken} onStart={(row) => {
          if (!mayReplaceForm(msg('admin-proposal-replace-confirm'))) return;
          setDuplicate(null);
          untouched.current = {...defaults, title: row.title, phaseRoute: data.phaseRoutes[0]?.key ?? '',
            accessPolicy: 'invite_only', approval: {requestId: row.id, grantOrganizer: true}};
          setDraft(untouched.current);
          setCreateError(null);
          setCreatedLink(null);
          setNewOpen(true);
          newFormRef.current?.scrollIntoView({block: 'start'});
        }} />
        <LabelManager catalog={data} csrfToken={csrfToken} />

        {/* Folded by default (owner, 2026-10-09): creating a consultation is rare, the list is what a
            site admin comes for. It stays open once opened, so an error after Create stays in view. */}
        <details className="admin-form admin-fold" open={newOpen} ref={newFormRef}
          onToggle={(event) => setNewOpen(event.currentTarget.open)}>
          <summary><h2>{msg('admin-new-conv-heading')}</h2></summary>
          {!duplicate && !draft.round && !draft.approval && <ImportConfiguration catalog={data} onLoad={(config) => {
            if (!mayReplaceForm(msg('admin-new-replace-confirm'))) return;
            untouched.current = {...emptyConversation, ...config, accessPolicy: 'invite_only'};
            setDraft(untouched.current);
            setCreateError(null);
            setCreatedLink(null);
          }} />}
          <form onSubmit={submitConversation}>
            {draft.approval && <>
              {proposal ? <>
                <p>{msg('admin-proposal-review', proposal.username)}</p>
                <label className="checkbox-label">
                  <input type="checkbox" checked={draft.approval.grantOrganizer}
                    onChange={(event) => setDraft({...draft, approval: {
                      requestId: proposal.id, grantOrganizer: event.target.checked,
                    }})} />
                  {msg('admin-proposal-grant', proposal.username)}
                </label>
              </> : <p role="alert">{msg('adminconv-command-failed')}</p>}
              <button type="button" className="admin-row__text-button" onClick={cancelDuplicate}>{msg('common-cancel')}</button>
            </>}
            {draft.round && <>
              <p>{msg('admin-config-review', draft.round.seedStatements.length, draft.round.recommendationTier)}</p>
              <ol>{draft.round.seedStatements.map((row, i) => <li key={i}>
                {row.text}{row.meta && ' (' + msg('admin-config-meta') + ')'}
              </li>)}</ol>
              <button type="button" className="admin-row__text-button" onClick={cancelDuplicate}>{msg('common-cancel')}</button>
            </>}
            {data.creation.mode === 'manual_polis_id' && <label className="admin-field">{msg('admin-config-polis-id')}
              <input required value={draft.polisId ?? ''} onChange={(event) => setDraft({...draft, polisId: event.target.value})} />
            </label>}
            {duplicate && <p className="settings-hint">
              {msg('admin-duplicate-of', duplicate.sourceTitle)}{' '}
              <button type="button" className="admin-row__text-button" onClick={cancelDuplicate}>{msg('common-cancel')}</button>
            </p>}
            <label className="admin-field admin-field--medium">{msg('admin-label-slug')}<input type="text" className="admin-mono" placeholder={msg('admin-slug-ph')} required pattern="[a-z0-9]+(-[a-z0-9]+)*" title={msg('admin-slug-title')} value={draft.slug} onChange={(event) => setDraft({...draft, slug: event.target.value})} /></label>
            <ConsultationSetup options={data.wikiOptions} value={draft} onChange={(changes) => setDraft({...draft, ...changes})} />
            <label className="admin-field">{msg('admin-label-title')}<input type="text" required value={draft.title} onChange={(event) => setDraft({...draft, title: event.target.value})} /></label>
            <label className="admin-field admin-field--medium">{msg('admin-label-access')}<select value={draft.accessPolicy} onChange={(event) => setDraft({...draft, accessPolicy: event.target.value as CreateRequest['accessPolicy']})}><option value="public">{msg('admin-common-policy-open')}</option><option value="invite_only">{msg('admin-common-policy-invited')}</option>{!draft.approval && <option value="demo">{msg('admin-common-policy-practice')}</option>}</select></label>
            <label className="admin-field admin-field--medium">{msg('admin-label-route')}<select value={draft.phaseRoute} onChange={(event) => setDraft({...draft, phaseRoute: event.target.value})}>{data.phaseRoutes.map((route) => <option key={route.key} value={route.key}>{route.label}</option>)}</select></label>
            {/* No eligibility policy here: a policy is checked only under wiki-based access
                (owner, 2026-12-02, answer 2b), which a new consultation does not have, and the
                server ignores one sent. It is chosen in Settings, under the wiki-based answer
                (owner, 2026-12-09, S1). */}
            {/* Closed details still render their contents: mount the editors, and so load
                their code, only once the form is open. The boundary keeps the fields visible. */}
            {newOpen && <Suspense fallback={<p role="status">{msg('common-loading')}</p>}>
              <MarkdownTextEditor label={msg('admin-label-intro-markdown')} rows={4} value={draft.introMarkdown} onChange={(markdown) => setDraft((current) => ({...current, introMarkdown: markdown}))} />
              <MarkdownTextEditor label={msg('admin-label-outro-markdown')} rows={4} value={draft.outroMarkdown} onChange={(markdown) => setDraft((current) => ({...current, outroMarkdown: markdown}))} />
            </Suspense>}
            {duplicate && <>
              <fieldset className="access-choices">
                <legend>{msg('admin-duplicate-statements')}</legend>
                {duplicateStatementChoices.map(([choice, label]) => (
                  <label className="access-choice" key={choice}>
                    <input type="radio" name="duplicate_statements" value={choice} checked={duplicate.seedStatements === choice} onChange={() => setDuplicate({...duplicate, seedStatements: choice})} />
                    <span>{msg(label)}</span>
                  </label>
                ))}
              </fieldset>
              <label className="checkbox-label"><input type="checkbox" checked={duplicate.roles} onChange={(event) => setDuplicate({...duplicate, roles: event.target.checked})} />{msg('admin-duplicate-roles')}</label>
            </>}
            <div className="admin-form__actions">
              <button type="submit" className="admin-button admin-button--primary" disabled={creation.isPending || Boolean(draft.approval && !proposal)}>{msg('admin-btn-create-conv')}</button>
            </div>
            {createError && <p className="admin-error" role="alert">{createError}{createdLink && <>{' '}<InternalLink href={createdLink}>{msg('admin-btn-manage')}</InternalLink></>}</p>}
          </form>
        </details>

        {/* One "Site admins" section: who they are, and directly below them the field that
            grants it (owner, 2026-10-09). Folded like New consultation, and it stays open once
            opened, so a refusal at the field stays in view. */}
        <details className="admin-form admin-fold" open={adminsOpen}
          onToggle={(event) => setAdminsOpen(event.currentTarget.open)}>
          <summary><h2>{msg('admin-globals-heading')}</h2>{' '}<span className="admin-count">({adminCount})</span></summary>
          {/* One row per site admin: a list, not a table, since there is one column. Those
              set in the server configuration cannot be removed here, so they say where they
              come from instead of offering Remove. Your own row is a plain row too: you cannot
              remove your own site admin access. */}
          {adminCount ? <ul className="admin-rows">
            {data.configuredAdmins.map((name) => <li className="admin-row" key={`configured-${name}`}>
              <div className="admin-row__text">{name}<span className="admin-row__suffix">{' · '}{msg('admin-site-admin-configured')}</span></div>
            </li>)}
            {data.globalAdmins.map((admin) => <li className="admin-row" key={admin.participantId}>
              <div className="admin-row__text">{admin.username}</div>
              {!admin.self && <div className="admin-row__actions">
                <button type="button" className="admin-row__text-button" disabled={membership.isPending} onClick={() => membership.mutate({participantId: admin.participantId, granted: false})}>{msg('admin-btn-remove')}{' '}<span className="sr-only">{`— ${admin.username}`}</span></button>
              </div>}
            </li>)}
          </ul> : <p className="admin-empty">{msg('admin-globals-empty')}</p>}
          <form onSubmit={submitGrant}>
            <label className="admin-field admin-field--medium">{msg('admin-label-wm-username')}<input type="text" required autoComplete="off" value={username}
              {...(grantError ? {'aria-invalid': true, 'aria-describedby': grantErrorId} : {})}
              onChange={(event) => setUsername(event.target.value)} /></label>
            {grantError && <p className="admin-error" id={grantErrorId} role="alert">{grantError}</p>}
            <div className="admin-form__actions">
              <button type="submit" className="admin-button admin-button--primary" disabled={grant.isPending}>{msg('admin-btn-grant')}</button>
            </div>
          </form>
        </details>

        <AdminReminderTest csrfToken={csrfToken} />
      </div>
    </AdminShell>
  );
}
