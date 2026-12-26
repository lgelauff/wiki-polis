import {useCallback, useEffect, useId, useRef, useState, type FormEvent} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {
  adminFeaturedWorkspaceQuery,
  adminLifecycleQuery,
  adminSettingsQuery,
  deleteAdminFeaturedArgument,
  deleteAdminFeaturedSelection,
  putAdminFeaturedArgument,
  putAdminFeaturedText,
  putAdminFeaturedStatement,
} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {cleanText, countCharacters, MAX_CHARACTERS} from '../../text-rules';
import {usePercentFormat} from '../../i18n/numbers';
import {AdminShell} from './admin-shell';
import {AdminTime} from './admin-time';
import {StatementProvenance} from './admin-provenance';
import {AdminTabStrip} from './admin-tab-strip';
import {moderationTabs} from './admin-moderation-tabs';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {displayStatementNumber} from '../../statement-number';

type Workspace = components['schemas']['AdminFeaturedWorkspace'];
type Selected = components['schemas']['AdminFeaturedSelection'];
type Candidate = components['schemas']['AdminFeaturedCandidate'];

/** A refusal in the page's words: the server's message is for developers (plan_i18n.md
 *  rule 4). Removing the last featured statement while argument mapping runs has its own. */
function errorMessage(msg: Message, error: Error): string {
  return error instanceof ApiContractError && error.code === 'last_featured_statement_protected'
    ? msg('flash-last-featured-remove') : msg('adminconv-command-failed');
}

/** The start of a text, to tell one row's buttons from the next one's: every row has the
 *  same Remove, Hide and Delete, so their accessible names carry this after the visible
 *  word (which stays first, as the name a voice-control user says). */
function excerpt(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > 60 ? `${flat.slice(0, 59)}…` : flat;
}

/** A row control's accessible name: its visible word, then what it acts on. An attribute,
 *  not hidden text: hidden text is still text, so a row read without the stylesheet (a
 *  reader view, a translation, a copy) showed each argument again after its own (#758). */
function rowName(word: string, target: string): string {
  return `${word} — ${target}`;
}

/** Correcting a typo in a selected statement (#600). Only the app's copy changes; the
 *  server refuses outside the window, and says why, if the phase moved meanwhile. */
function CorrectText({selection, conversationId, csrfToken, onDone, onClosed, onCancel}: {
  selection: Selected;
  conversationId: number;
  csrfToken: string;
  onDone: () => void;
  /** The window closed meanwhile: reload, so the Correct button goes once this closes. */
  onClosed: () => void;
  onCancel: () => void;
}) {
  const msg = useMessage();
  const ids = useId();
  const [text, setText] = useState(selection.text ?? '');
  const cleaned = cleanText(text);
  const characters = countCharacters(cleaned);
  const overLimit = Math.max(0, characters - MAX_CHARACTERS);
  const save = useMutation({
    mutationFn: () => putAdminFeaturedText(
      conversationId, selection.featuredId, {text: cleaned}, csrfToken,
    ),
    onSuccess: onDone,
    onError: (failure) => {
      if (failure instanceof ApiContractError && failure.code === 'correction_closed') onClosed();
    },
  });
  const code = save.error instanceof ApiContractError ? save.error.code : null;
  const error = save.error
    ? (code === 'correction_closed' ? msg('featured-correct-closed')
      : code === 'duplicate_statement' ? msg('featured-correct-duplicate')
      : msg('adminconv-command-failed'))
    : null;
  const describedBy = [`${ids}-hint`, `${ids}-count`, error ? `${ids}-error` : null]
    .filter(Boolean).join(' ');
  return (
    <div className="admin-row__edit">
      <label htmlFor={`${ids}-text`}>{msg('featured-correct-label', displayStatementNumber(selection.statementId))}</label>
      <textarea id={`${ids}-text`} rows={3} value={text} autoFocus
        aria-describedby={describedBy} aria-invalid={overLimit > 0 || !cleaned || undefined}
        onChange={(event) => setText(event.target.value)} />
      <p className="settings-hint" id={`${ids}-hint`}>{msg('featured-correct-hint')}</p>
      <p className="settings-hint" id={`${ids}-count`}>
        {overLimit > 0 ? msg('conv-composer-over-limit', overLimit) : msg('conv-composer-charcount', characters)}
      </p>
      {error && <p className="field-error" id={`${ids}-error`} role="alert">{error}</p>}
      <div className="admin-row__actions">
        <button type="button" className="admin-button admin-button--primary"
          disabled={save.isPending || !cleaned || overLimit > 0}
          onClick={() => save.mutate()}>{save.isPending ? msg('admin-saving') : msg('admin-save')}</button>
        <button type="button" className="btn-muted" onClick={onCancel}>{msg('common-cancel')}</button>
      </div>
    </div>
  );
}

function SelectedRow({
  selection,
  conversationId,
  csrfToken,
  informedVotingLive,
  canCorrect,
  refresh,
  showError,
}: {
  selection: Selected;
  conversationId: number;
  csrfToken: string;
  informedVotingLive: boolean;
  canCorrect: boolean;
  refresh: () => void;
  showError: (message: string) => void;
}) {
  const msg = useMessage();
  const [correcting, setCorrecting] = useState(false);
  // Save and Cancel close the form; focus goes back to the button that opened it.
  const correctButton = useRef<HTMLButtonElement>(null);
  const [returnFocus, setReturnFocus] = useState(false);
  useEffect(() => {
    if (returnFocus && !correcting) {
      correctButton.current?.focus();
      setReturnFocus(false);
    }
  }, [returnFocus, correcting]);
  const closeCorrecting = () => { setCorrecting(false); setReturnFocus(true); };
  const remove = useMutation({
    mutationFn: () => deleteAdminFeaturedSelection(
      conversationId, selection.featuredId, csrfToken,
    ),
    onSuccess: refresh,
    onError: (error: Error) => showError(errorMessage(msg, error)),
  });
  const visibility = useMutation({
    mutationFn: ({id, hidden}: {id: number; hidden: boolean}) => (
      putAdminFeaturedArgument(conversationId, id, {hidden}, csrfToken)
    ),
    onSuccess: refresh,
    onError: (error: Error) => showError(errorMessage(msg, error)),
  });
  const deletion = useMutation({
    mutationFn: (id: number) => deleteAdminFeaturedArgument(
      conversationId, id, csrfToken,
    ),
    onSuccess: refresh,
    onError: (error: Error) => showError(errorMessage(msg, error)),
  });
  return (
    <li className="admin-row">
      <div className="admin-row__text">
        <span className="admin-row__id">#{displayStatementNumber(selection.statementId)}</span>{' '}
        {selection.text ?? '—'}
        {selection.hidden && <span className="admin-row__suffix"> · {msg('featured-statement-hidden')}</span>}
        {selection.provenance && <StatementProvenance provenance={selection.provenance} />}
      </div>
      {correcting && (
        <CorrectText selection={selection} conversationId={conversationId} csrfToken={csrfToken}
          onDone={() => { closeCorrecting(); refresh(); }} onClosed={refresh}
          onCancel={closeCorrecting} />
      )}
      <div className="admin-row__actions">
        {canCorrect && !correcting && (
          <button type="button" className="admin-row__text-button" ref={correctButton} onClick={() => setCorrecting(true)}
            aria-label={rowName(msg('featured-correct-button'), `#${displayStatementNumber(selection.statementId)}`)}>
            {msg('featured-correct-button')}
          </button>
        )}
        {/* Not red: a removed statement can be featured again. */}
        <button type="button" className="admin-row__text-button" disabled={remove.isPending}
          aria-label={rowName(msg('admin-btn-remove'), `#${displayStatementNumber(selection.statementId)}`)}
          onClick={() => {
            if (!informedVotingLive || globalThis.confirm(msg('featured-remove-live-confirm'))) remove.mutate();
          }}>
          {msg('admin-btn-remove')}
        </button>
      </div>
      {/* Its arguments, one small row each: side, text, who and when, its state in words,
          and what can be done to it. */}
      {selection.arguments.length ? (
        <ul className="admin-row__sub" aria-label={msg('featured-arguments-label')}>
          {selection.arguments.map((argument) => (
            <li key={argument.id}>
              <span className="admin-row__suffix">
                {argument.side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}
              </span>
              {' '}<span>{argument.body}</span>{' '}
              <span className="admin-row__suffix">
                {argument.proposerPseudonym ?? '—'}
                {argument.createdAt && <>{' · '}<AdminTime value={argument.createdAt} /></>}
                {argument.hidden && <>{' · '}{msg('featured-arg-hidden')}</>}
              </span>
              <span className="admin-row__actions">
                <button type="button" className="admin-row__text-button" disabled={visibility.isPending}
                  aria-label={rowName(argument.hidden ? msg('featured-arg-unhide') : msg('featured-arg-hide'), excerpt(argument.body))}
                  onClick={() => visibility.mutate({id: argument.id, hidden: !argument.hidden})}>
                  {argument.hidden ? msg('featured-arg-unhide') : msg('featured-arg-hide')}
                </button>
                {/* Red and confirmed: deleting an argument and its ratings cannot be undone. */}
                <button type="button" className="admin-row__text-button admin-row__text-button--danger"
                  disabled={deletion.isPending}
                  aria-label={rowName(msg('featured-arg-delete'), excerpt(argument.body))}
                  onClick={() => {
                    if (globalThis.confirm(msg('featured-arg-delete-confirm'))) deletion.mutate(argument.id);
                  }}>
                  {msg('featured-arg-delete')}
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : <p className="admin-row__note admin-row__suffix">{msg('featured-no-args')}</p>}
    </li>
  );
}

/** A row as the server sends it. Below the floor the agreement share and the agree,
 *  disagree and pass counts are all withheld (null), so the share cannot be worked back from
 *  the counts (#233); only the total stays. Otherwise the share is a whole percent, marked at
 *  the mark share. The server applies the floor and rounds; the page only shows the result. */
function CandidateRow({candidate, guidance, rank, pending, onConfirm}: {
  candidate: Candidate;
  rank: number | null;
  guidance: Workspace['guidance'];
  pending: boolean;
  onConfirm: () => void;
}) {
  const msg = useMessage();
  const percentage = usePercentFormat();
  const {agreementPercent, agreementMarked} = candidate.votes;
  const markLabel = msg('featured-agreement-mark', percentage(guidance.agreementMarkShare * 100, {digits: 0}));
  const few = msg('featured-agreement-few', guidance.agreementFloor);
  // A withheld count: the dash is for the eye, the reason is read out and shown on hover.
  const count = (value: number | null) => value ?? <>
    <span aria-hidden="true" title={few}>—</span><span className="sr-only">{few}</span>
  </>;
  return (
    <tr>
      {rank !== null && <td className="admin-num">{rank}</td>}
      <td className="admin-num">{displayStatementNumber(candidate.statementId)}</td>
      <td>
        {candidate.text}
        {candidate.provenance && <StatementProvenance provenance={candidate.provenance} />}
      </td>
      {/* A seed statement is marked with a check that names itself. */}
      <td>{candidate.seed && <span title={msg('featured-th-seed')} aria-label={msg('featured-th-seed')} role="img">✓</span>}</td>
      <td className="admin-num">{count(candidate.votes.agree)}</td>
      <td className="admin-num">{count(candidate.votes.pass)}</td>
      <td className="admin-num">{count(candidate.votes.disagree)}</td>
      <td className="admin-num">{candidate.votes.total}</td>
      {rank === null && <td className="admin-num">
        {agreementPercent === null
          ? few
          : percentage(agreementPercent, {digits: 0})}
        {/* A high agree share is marked with a symbol that names itself. */}
        {agreementMarked && <> <span title={markLabel} aria-label={markLabel} role="img">▲</span></>}
      </td>}
      <td>
        <button type="button" className="admin-row__text-button" disabled={pending} onClick={onConfirm}
          aria-label={rowName(msg('featured-btn-confirm'), `#${displayStatementNumber(candidate.statementId)}`)}>
          {msg('featured-btn-confirm')}
        </button>
      </td>
    </tr>
  );
}

type View = 'all' | 'clearMajority' | 'strongMajority' | 'divided';

/** The server orders the eligible statement IDs. Changing the view is a local read,
 *  independent of confirmation. The existing Agreement column excludes no opinion,
 *  so only show it on the unranked list. */
function FeaturedCandidates({candidates, guidance, pending, onConfirm}: {
  candidates: Candidate[];
  guidance: Workspace['guidance'];
  pending: boolean;
  onConfirm: (id: number) => void;
}) {
  const msg = useMessage();
  const percentage = usePercentFormat();
  const percent = (n: number) => percentage(n, {digits: 0});
  const noteId = useId();
  const [view, setView] = useState<View>('all');
  const {advice} = guidance;
  const {clearMajorityPercent: line, marginPoints} = advice;
  const ranked = view !== 'all';
  const byId = new Map(candidates.map((row) => [row.statementId, row]));
  const rows = ranked ? advice[view].flatMap((id) => byId.get(id) ?? []) : candidates;
  const rule = {
    all: msg('featured-agreement-note', guidance.agreementFloor),
    clearMajority: msg('featured-advice-clear-rule', percent(line), percent(line - marginPoints), percent(line + marginPoints)),
    strongMajority: msg('featured-advice-strong-rule'),
    divided: msg('featured-advice-divided-rule'),
  }[view];

  return (
    <>
      <h2>{msg('featured-suggestions-heading')}</h2>
      {!candidates.length ? <p className="admin-empty">{msg('featured-suggestions-empty')}</p> : <>
        <label className="admin-sort">
          {msg('featured-advice-label')}
          <select value={view} aria-describedby={noteId} onChange={(event) => setView(event.target.value as View)}>
            <option value="all">{msg('featured-advice-all')}</option>
            <option value="clearMajority">{msg('featured-advice-clear')}</option>
            <option value="strongMajority">{msg('featured-advice-strong')}</option>
            <option value="divided">{msg('featured-advice-divided')}</option>
          </select>
        </label>
        <p className="admin-note" id={noteId} aria-live="polite">
          {rule}
          {ranked && <> {msg('featured-advice-minimum', advice.minimumResponses, guidance.agreementFloor)}</>}
        </p>
        {!rows.length ? <p className="admin-empty" role="status">{msg('featured-advice-empty')}</p> : (
          <div className="admin-table-wrap">
            <table className="admin-table" aria-describedby={noteId}>
              <thead><tr>
                {ranked && <th className="admin-num">{msg('featured-advice-rank')}</th>}
                <th>{msg('featured-th-number')}</th><th>{msg('featured-th-text')}</th><th>{msg('featured-th-seed')}</th>
                <th className="admin-num">{msg('featured-th-agree')}</th><th className="admin-num">{msg('report-col-no-opinion')}</th>
                <th className="admin-num">{msg('featured-th-disagree')}</th><th className="admin-num">{msg('featured-th-votes')}</th>
                {!ranked && <th className="admin-num">{msg('featured-th-agreement')}</th>}
                <th>{msg('admin-th-actions')}</th>
              </tr></thead>
              <tbody>
                {rows.map((candidate, i) => (
                  <CandidateRow key={candidate.statementId} candidate={candidate} guidance={guidance}
                    rank={ranked ? i + 1 : null} pending={pending} onConfirm={() => onConfirm(candidate.statementId)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </>}
    </>
  );
}

export function AdminFeaturedPage({conversationId, csrfToken}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const options = adminFeaturedWorkspaceQuery(conversationId);
  const {data} = useSuspenseQuery(options);
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const [manualId, setManualId] = useState('');
  // The add-by-number form's refusal, said at its field; the row actions' refusals are toasts.
  const [manualError, setManualError] = useState<string | null>(null);
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismissToast = useCallback(() => setToast(null), []);
  const manualErrorId = useId();
  function refresh() {
    void queryClient.invalidateQueries({queryKey: options.queryKey});
  }
  function showError(message: string) {
    setToast({id: Date.now(), category: 'error', message});
  }
  const selection = useMutation({
    mutationFn: ({id, source}: {id: number; source: 'system' | 'manual'}) => (
      putAdminFeaturedStatement(conversationId, id, {source}, csrfToken)
    ),
    onSuccess: () => {
      setManualId('');
      setManualError(null);
      refresh();
    },
    onError: (error: Error, {source}) => {
      const message = errorMessage(msg, error);
      if (source === 'manual') setManualError(message);
      else showError(message);
    },
  });
  function select(id: number, source: 'system' | 'manual') {
    if (!data.phase.informedVotingLive || globalThis.confirm(msg('featured-select-live-confirm'))) {
      selection.mutate({id, source});
    }
  }
  function submitManual(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = Number(manualId);
    if (Number.isInteger(id) && id >= 0) select(id, 'manual');
  }

  return (
    <AdminShell
      title={msg('adminconv-doc-title', lifecycle.conversation.title)}
      data={lifecycle}
      gatingType={settings.conversation.gatingType}
      section="moderation"
      subPage={msg('featured-crumb')}
      toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
    >
      <div className="admin-page">
        <h1>{msg('admin-shell-moderation')}</h1>
        <AdminTabStrip label={msg('admin-shell-moderation')}
          tabs={moderationTabs(conversationId, msg)} current="featured" />

        <h2>{msg('featured-confirmed-heading')}{' '}<span className="admin-count">({data.selected.length})</span></h2>
        {data.selected.length ? (
          <ul className="admin-rows">
              {data.selected.map((row) => (
                <SelectedRow
                  key={row.featuredId}
                  selection={row}
                  conversationId={conversationId}
                  csrfToken={csrfToken}
                  informedVotingLive={data.phase.informedVotingLive}
                  canCorrect={data.capabilities.correctText}
                  refresh={refresh}
                  showError={showError}
                />
              ))}
          </ul>
        ) : <p className="admin-empty">{msg('featured-empty')}</p>}

        {/* Without the statistics database there are no suggestions: the section is left
            out rather than shown with a note about configuration. Adding by number still works. */}
        {data.dataAvailability.candidates && (
          <FeaturedCandidates candidates={data.candidates} guidance={data.guidance}
            pending={selection.isPending} onConfirm={(id) => select(id, 'system')} />
        )}

        <h2>{msg('featured-addnumber-heading')}</h2>
        <div className="admin-form">
          <form onSubmit={submitManual}>
            <input type="hidden" name="csrf_token" value={csrfToken} />
            <label className="admin-field admin-field--short">{msg('featured-label-number')}
              <input type="number" name="tid" min="0" required className="admin-mono" value={manualId}
                {...(manualError ? {'aria-invalid': true, 'aria-describedby': manualErrorId} : {})}
                onChange={(event) => setManualId(event.target.value)} />
            </label>
            {manualError && <p className="admin-error" id={manualErrorId} role="alert">{manualError}</p>}
            <div className="admin-form__actions">
              <button type="submit" className="admin-button admin-button--primary" disabled={selection.isPending}>{msg('featured-addnumber-heading')}</button>
            </div>
          </form>
        </div>
      </div>
    </AdminShell>
  );
}
