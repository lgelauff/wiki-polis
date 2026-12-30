import {Fragment, useCallback, useId, useLayoutEffect, useRef, useState} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';
import {useNavigate} from 'react-router-dom';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {
  adminActivityQuery,
  adminCatalogQuery,
  adminLifecycleQuery,
  adminRoleRosterQuery,
  adminSettingsQuery,
  adminTerminationQuery,
  conversationLaneQuery,
  createAdminPhase6Initialization,
  createAdminParticipationEnd,
  createAdminPublication,
  deleteAdminConversation,
  putAdminArchive,
  putAdminPause,
  putAdminPhase,
  putAdminPhases,
  putAdminRoles,
  putAdminSchedule,
  staffReminderQuery,
} from '../../api/queries';
import {AdminActivity} from './admin-activity';
import {AdminShell} from './admin-shell';
import {useAnnouncer} from './admin-announcer';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {InternalLink} from '../../internal-link';
import {useLocale, useMessage, type Message} from '../../i18n/messages';
import {accessPolicyLabel, phaseEffect, phaseLabel, readinessLabel, routeLabel, tileLabel, tileNote} from '../../i18n/server-labels';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {formatCount, useReportedPercentFormat} from '../../i18n/numbers';
import {intlLocale, useDateFormat} from '../../i18n/dates';
import {AdminParticipantReminder} from './admin-participant-reminder';
import {AdminStaffReminder} from './admin-staff-reminder';
import {AdminUpdatesDownload} from './admin-updates-download';

type Lifecycle = components['schemas']['AdminLifecycle'];
type PhaseTransitionReceipt = components['schemas']['AdminPhaseAdvanceReceipt']['transition'];

/** Collapse a phase-advance receipt into one toast, keeping the worst severity.
 *
 * The receipt can carry up to three independent notices (visibility desync, a Phase 6
 * re-seed message, and the move confirmation). The toast surface shows one message at a
 * time, so they are concatenated in server order and the category is the most severe of
 * them — a partial failure must never render as a green success.
 *
 * Severity is decided by `visibilitySynced` and by the server's own `phase6SyncMessage`,
 * never by the localised copy: translating `flash-move-sync-failed` cannot turn a partial
 * failure green. */
export function phaseTransitionToast(
  msg: Message,
  transition: PhaseTransitionReceipt,
): {category: LegacyToastMessage['category']; message: string} {
  const parts: string[] = [];
  let category: LegacyToastMessage['category'] = 'success';
  if (!transition.visibilitySynced) {
    category = 'error';
    parts.push(msg('flash-move-sync-failed'));
  }
  if (transition.phase6SyncMessage) {
    if (category !== 'error' && transition.phase6SyncMessage.includes('check manually')) {
      category = 'warning';
    }
    parts.push(transition.phase6SyncMessage);
  }
  parts.push(msg('flash-moved-to', phaseLabel(msg, transition.targetKey, transition.targetLabel)));
  return {category, message: parts.join(' ')};
}
type Settings = components['schemas']['AdminSettings'];
type RoleRoster = components['schemas']['AdminRoleRoster'];
type Role = 'moderator' | 'organizer';

/** The server's own error copy is deliberately not keyed (see v2/i18n/README.md), so a
 *  contract error is shown verbatim; only the fallback comes from the catalogue. */
function message(msg: Message, error: Error): string {
  return error instanceof ApiContractError ? error.message : msg('adminconv-command-failed');
}

function useRedesignStyles() {
  useLayoutEffect(() => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = '/static/redesign.css';
    link.dataset.reactLegacyRedesign = 'true';
    document.head.appendChild(link);
    return () => link.remove();
  }, []);
}

function countdown(msg: Message, value: string): string {
  const seconds = Math.max(0, Math.floor((new Date(value).getTime() - Date.now()) / 1000));
  return seconds ? duration(msg, seconds) : msg('adminconv-due-now');
}

function duration(msg: Message, seconds: number): string {
  const days = Math.floor(seconds / 86400); seconds -= days * 86400;
  const hours = Math.floor(seconds / 3600); seconds -= hours * 3600;
  const minutes = Math.floor(seconds / 60);
  return [
    days && msg('adminconv-countdown-days', days),
    hours && msg('adminconv-countdown-hours', hours),
    minutes && msg('adminconv-countdown-minutes', minutes),
  ].filter(Boolean).join(' ') || msg('adminconv-countdown-lt1m');
}

/** Advanced-toggle names, which are deliberately more explicit than the phase labels the
 *  server sends for the guided stepper. A literal map rather than an interpolated key, so
 *  every message name stays greppable from the catalogue. */
const ADVANCED_PHASE_KEY: Record<string, string> = {
  submission: 'adminconv-phase-submission',
  featured_selection: 'adminconv-phase-personal',
  argument_mapping: 'adminconv-phase-argmap',
  cleanup: 'adminconv-phase-cleanup',
  informed_voting: 'adminconv-phase-informed',
  public_results: 'adminconv-phase-public',
};

function advancedPhaseLabel(msg: Message, key: string, fallback: string): string {
  const messageKey = ADVANCED_PHASE_KEY[key];
  return messageKey ? msg(messageKey) : fallback;
}

function utcInput(value: string | null): string {
  return value ? new Date(value).toISOString().slice(0, 16) : new Date().toISOString().slice(0, 16);
}

function PhaseReturns({rows}: {rows: components['schemas']['AdminPhaseReturn'][]}) {
  const msg = useMessage();
  const locale = useLocale();
  const percent = useReportedPercentFormat();
  return <section aria-labelledby="phase-returns">
    <h3 id="phase-returns" className="phase-stats-group-label">{msg('adminconv-returns-heading')}</h3>
    <dl className="phase-stats phase-stats--grouped">
      {rows.map((row) => <div key={row.phase}>
        <dt className="phase-stat-label">{phaseLabel(msg, row.phase)}</dt>
        <dd className="phase-stat-value">{percent(row.percentage)}</dd>
        {row.returned !== null && row.explore !== null && <dd>{msg('adminconv-returns-count',
          formatCount(locale, row.returned), formatCount(locale, row.explore))}</dd>}
        {row.scheduled !== null && <dd className="phase-stat-note">{row.scheduled
          ? msg('adminconv-returns-scheduled') : msg('adminconv-returns-manual')}</dd>}
        {row.medianMinutes !== null && <dd className="phase-stat-note">
          {msg('adminconv-returns-time', duration(msg, row.medianMinutes * 60))}
        </dd>}
      </div>)}
    </dl>
    <p className="muted" style={{fontSize: 13, marginTop: 8}}>{msg('adminconv-returns-explanation')}</p>
  </section>;
}

function PhaseStatistics({data}: {data: Lifecycle}) {
  const shown = data.statistics.groups.filter((group) => group.tiles.length);
  const summary = data.statistics.informedVoting;
  const msg = useMessage();
  return <>
    {data.statistics.upstreamUnavailable && <div className="phase-stats-warning" role="status">
      <span aria-hidden="true">⚠️</span>
      <span dangerouslySetInnerHTML={richHtml(msg('adminconv-stats-warning'))} />
    </div>}
    {shown.map((group, groupIndex) => <Fragment key={group.key}>
      {!data.phase.linear && <div id={`psg-${groupIndex + 1}`} className="phase-stats-group-label">{phaseLabel(msg, group.key, group.label)}</div>}
      <dl className={`phase-stats${data.phase.linear ? '' : ' phase-stats--grouped'}`} aria-labelledby={data.phase.linear ? undefined : `psg-${groupIndex + 1}`}>
        {group.tiles.map((tile) => {
          const note = tileNote(msg, tile);
          return <div key={tile.key}>
            <dt className="phase-stat-value">{tile.value}{tile.unit && <span className="unit">{tile.unit}</span>}</dt>
            <dd className="phase-stat-label">{tileLabel(msg, tile)}{note && <div className="phase-stat-note">{note}</div>}</dd>
          </div>;
        })}
      </dl>
    </Fragment>)}
    {summary && <div className="phase-stats phase-stats--p6" style={{marginTop: '.75rem', paddingTop: '.75rem', borderTop: '1px solid var(--hairline)'}}>
      <div><div className="phase-stat-label" style={{marginBottom: 3}}>{msg('adminconv-informed-voting-label')}</div>
        {summary.participants !== null ? <div><div className="phase-stat-value">{summary.participants}</div><div className="phase-stat-label">{msg('adminconv-participants-round6')}</div></div> : <div className="muted" style={{fontSize: 12}}>{msg('adminconv-participant-count-unavailable')}</div>}
      </div>
      {summary.statementCount > 0 && <><div><div className="phase-stat-value">{summary.statementCount}</div><div className="phase-stat-label">{msg('adminconv-statements-voted-on')}</div></div>
        {summary.largestShift && <div style={{gridColumn: '1/-1', marginTop: '.25rem'}}><div className="phase-stat-label" style={{marginBottom: 3}}>{msg('adminconv-largest-shift')}</div><span style={{fontSize: 13}}>“{summary.largestShift.text.length > 65 ? `${summary.largestShift.text.slice(0, 59)}…` : summary.largestShift.text}”</span>{summary.largestShift.shift !== null && <span className={`p6-shift ${summary.largestShift.shift > 0 ? 'p6-shift--up' : summary.largestShift.shift < 0 ? 'p6-shift--down' : ''}`} style={{marginLeft: '.4rem'}}>{summary.largestShift.shift > 0 && '+'}{summary.largestShift.shift}%</span>}</div>}
      </>}
      {(summary.excludedStatementCount > 0 || summary.excludedParticipantCount > 0) && <div style={{gridColumn: '1/-1', fontSize: 11, color: 'var(--muted)'}}>{msg('adminconv-moderation')} {summary.excludedStatementCount > 0 && msg('adminconv-stmt-excluded', summary.excludedStatementCount)} {summary.excludedParticipantCount > 0 && msg('adminconv-participant-excluded', summary.excludedParticipantCount)}</div>}
    </div>}
    {data.capabilities.editSettings && !!data.statistics.returns?.length &&
      <PhaseReturns rows={data.statistics.returns} />}
  </>;
}

function RoleSection({conversationId, csrfToken, roster, refresh, fail}: {
  conversationId: number; csrfToken: string; roster: RoleRoster;
  refresh: () => void; fail: (error: Error) => void;
}) {
  const msg = useMessage();
  const [participantId, setParticipantId] = useState('');
  const [role, setRole] = useState<Role>('moderator');
  const mutation = useMutation({
    mutationFn: ({id, roles}: {id: number; roles: Role[]}) => putAdminRoles(conversationId, id, {roles}, csrfToken),
    onSuccess: refresh,
    onError: fail,
  });
  const roleCount = roster.assignments.reduce((total, row) => total + row.roles.length, 0);
  return <div className="console-section">
    <div className="console-section-label">{msg('adminconv-roles-label')}</div>
    <details className="phase-advanced">
      <summary>{roleCount > 0 ? msg('adminconv-roles-summary-count', roleCount) : msg('adminconv-roles-summary')}</summary>
      {roleCount > 0 ? <table className="admin-table" style={{marginTop: '.75rem'}}><thead><tr><th>{msg('admin-th-participant')}</th><th>{msg('adminconv-th-role')}</th><th /></tr></thead><tbody>
        {roster.assignments.flatMap((assignment) => assignment.roles.map((assignedRole) => <tr key={`${assignment.participantId}-${assignedRole}`}>
          <td>{assignment.username}</td><td>{assignedRole}</td><td>{roster.capabilities.manageRoles && <form style={{display: 'inline'}} onSubmit={(event) => {event.preventDefault(); mutation.mutate({id: assignment.participantId, roles: assignment.roles.filter((item) => item !== assignedRole) as Role[]});}}><input type="hidden" name="csrf_token" value={csrfToken} /><button type="submit" className="btn-small btn-danger">{msg('admin-btn-remove')}</button></form>}</td>
        </tr>))}
      </tbody></table> : <p className="muted" style={{margin: '.75rem 0', fontSize: 14}}>{msg('adminconv-no-roles')}</p>}
      {roster.capabilities.manageRoles && <form style={{marginTop: '.5rem'}} onSubmit={(event) => {event.preventDefault(); const id = Number(participantId); if (!id) return; const current = roster.assignments.find((item) => item.participantId === id)?.roles ?? []; mutation.mutate({id, roles: [...new Set([...current, role])] as Role[]});}}>
        <input type="hidden" name="csrf_token" value={csrfToken} />
        <div className="edit-row-fields"><label>{msg('adminconv-label-participant')}<select required value={participantId} onChange={(event) => setParticipantId(event.target.value)}><option value="">{msg('adminconv-select-placeholder')}</option>{roster.candidates.map((candidate) => <option key={candidate.participantId} value={candidate.participantId}>{candidate.username}</option>)}</select></label><label>{msg('adminconv-label-role')}<select value={role} onChange={(event) => setRole(event.target.value as Role)}>{roster.availableRoles.map((item) => <option key={item} value={item}>{item}</option>)}</select></label></div>
        <button type="submit">{msg('adminconv-add-role')}</button>
      </form>}
    </details>
  </div>;
}

/** What the console knows about the consultation's configuration but does not own.
 *
 * Until this change the section carried a second copy of the settings form: title,
 * introduction, closing text, the eligibility event and label, and the complexity tier --
 * every one of them a field the settings page edits too. One setting with two editors is
 * how a change made on one screen gets silently written back by a stale copy held on the
 * other: the settings endpoint takes the whole representation at once, so each form had to
 * echo the other's fields untouched to avoid clobbering them. Editing now lives on the
 * settings page alone, which the console sidebar links to.
 *
 * What is left is read-only, and is deliberately what the settings page does *not* show:
 * the phase route and the Polis conversation id, neither of them writable after launch,
 * and the quantities the chosen tier recommends, which the readiness checks further up
 * this page are measured against. The tier is named here but chosen on the settings
 * page. */
function ConfigurationSection({settings}: {settings: Settings}) {
  const msg = useMessage();
  const tier = settings.recommendations.tiers.find(
    (item) => item.key === settings.recommendations.tier,
  );
  const factStyle = {fontSize: 13, margin: '.25rem 0'};
  return <div className="console-section">
    <div className="console-section-label">{msg('adminconv-config-label')}</div>
    <p className="muted" style={factStyle}>{msg('adminconv-label-route-locked')}: <strong>{routeLabel(msg, settings.conversation.phaseRoute, settings.conversation.phaseRouteLabel)}</strong></p>
    <p className="muted" style={factStyle}>{msg('adminconv-label-polis-id')}: <code>{settings.conversation.polisId}</code></p>
    <p className="muted" style={factStyle}>{msg('adminconv-label-tier')}: <strong>{tier?.label ?? settings.recommendations.tier}</strong></p>
    <details className="phase-advanced"><summary>{msg('adminconv-rec-summary')}</summary>
      <div className="panel" style={{marginTop: '.75rem'}}><p className="section-help">{msg('adminconv-rec-help')}</p>
        <div className="edit-row-fields">{Object.entries(tier?.quantities ?? {}).map(([key, value]) => <div className="recommendation-value" key={key}><span>{key.replaceAll('_', ' ')}</span><strong>{value}</strong></div>)}</div>
      </div>
    </details>
  </div>;
}

function ClosedDescription({lifecycle}: {lifecycle: Lifecycle}) {
  const msg = useMessage();
  const dates = useDateFormat();
  const reveal = lifecycle.conversation.identityReveal;
  const closedAt = lifecycle.conversation.closedAt
    ? dates.date(lifecycle.conversation.closedAt) : null;
  // The reveal-window sentences carry their own dates and counts as parameters rather
  // than being assembled around them, so a translation can reorder inside each sentence.
  const closed = msg('adminconv-closed-on', closedAt ?? '');
  if (reveal?.state === 'pending' && reveal.opensAt) {
    return <>{closed} {msg('adminconv-reveal-pending', dates.date(reveal.opensAt), reveal.daysLeft ?? 0)}</>;
  }
  if (reveal?.state === 'open' && reveal.closesAt) {
    return <>{closed} {msg('adminconv-reveal-open-date', dates.date(reveal.closesAt))}</>;
  }
  if (reveal?.state === 'expired') {
    return <>{closed} {msg('adminconv-reveal-ended')}</>;
  }
  return <>{closedAt ? closed : msg('adminconv-closed-undated')} {msg('adminconv-closed-cannot-reopen')}</>;
}

/** "Ending the consultation": End participation, publishing (Report window only) and the
 *  report preview are the organizers' and site admins' (owner, 2026-12-20); deleting,
 *  archiving and reopening stay with site admins, so organizers never load the termination
 *  state. */
function DangerSection({conversationId, csrfToken, lifecycle, siteAdmin, fail, onArchive, archivePending, onPublished, onMovedOn}: {
  conversationId: number; csrfToken: string; lifecycle: Lifecycle; siteAdmin: boolean; fail: (error: Error) => void;
  onArchive: (archived: boolean) => void; archivePending: boolean; onPublished: (lifecycle: Lifecycle) => void; onMovedOn: () => void;
}) {
  const msg = useMessage();
  const locale = useLocale();
  // The shorter route the server offers from Featured selection or Cleanup (#738); End
  // participation takes it (#770). Publishing is only offered in the Report window.
  const early = lifecycle.publicationReadiness.earlyClose;
  // The page sends the phase it shows (#762), as Move on does (#346): when the consultation
  // has moved since, the server answers transition_conflict and changes nothing.
  const sourcePhase = lifecycle.phase.steps[lifecycle.phase.currentIndex]?.key;
  const publication = useMutation({
    mutationFn: (confirmedPreconditionIds: string[]) => createAdminPublication(conversationId, {confirmedPreconditionIds, ...(sourcePhase ? {sourcePhase} : {})}, csrfToken),
    onSuccess: (result) => onPublished(result.lifecycle),
    onError: (error) => {
      if (error instanceof ApiContractError && error.code === 'transition_conflict') {
        setConfirmed([]);
        onMovedOn();
        return;
      }
      fail(error);
    },
  });
  // Ending participation early (#770) takes the same shorter route to the Report window,
  // without publishing: the team reviews there, then publishes. It sends sourcePhase too.
  const participationEnd = useMutation({
    mutationFn: (phaseRoute: string) => createAdminParticipationEnd(conversationId, {phaseRoute, ...(sourcePhase ? {sourcePhase} : {})}, csrfToken),
    onSuccess: (result) => onPublished(result.lifecycle),
    onError: (error) => {
      if (error instanceof ApiContractError && error.code === 'transition_conflict') {
        onMovedOn();
        return;
      }
      fail(error);
    },
  });
  // In the Report window on a route with an informed vote, but no informed voting round
  // (moved there with the advanced controls): Publish can never be offered (#770, point 3).
  const stuckWithoutInformedVote = lifecycle.publicationReadiness.windowOpen
    && lifecycle.publicationReadiness.preconditions.some((row) => row.id === 'phase6_initialized' && row.met === false);
  // Advanced controls can leave participation open alongside Report: neither Publish nor End
  // participation is offered then, and only a site admin can turn the other phases off.
  const active = lifecycle.phase.activeKeys;
  const reportWithOpenPhases = active.includes('public_results')
    && ['submission', 'argument_mapping', 'informed_voting'].some((key) => active.includes(key));
  const [confirmed, setConfirmed] = useState<string[]>([]);
  const closed = lifecycle.conversation.status === 'closed';
  const archived = lifecycle.conversation.status === 'archived';
  const cleanup = lifecycle.publicationReadiness.windowOpen;
  const skipped = early ? new Intl.ListFormat(intlLocale(locale), {type: 'conjunction'}).format(early.skippedPhases.map((phase) => phaseLabel(msg, phase.key, phase.label))) : '';
  const reportPath = escapeHtml(`/c/${lifecycle.conversation.slug}/report`);
  // A point not yet done links to the admin page where it is done (owner, 2026-12-20, #738).
  // No link for the report introduction (the report has no introduction field of its own)
  // nor for initializing informed voting (its button is on this page, for site admins).
  const base = `/admin/conversations/${conversationId}`;
  const readinessHref: Record<string, string> = {
    cleanup_reviewed_results: `${base}/report-preview${early ? `?route=${early.route}` : ''}`,
    cleanup_moderated_flagged: `${base}/moderation/flags`,
    cleanup_reviewed_exclusions: `${base}/moderation/people`,
    all_featured: `${base}/moderation/featured`,
  };
  const publicationItem = (id: string, serverLabel: string, done: boolean) => {
    const label = readinessLabel(msg, id, serverLabel);
    return !done && readinessHref[id] ? <InternalLink href={readinessHref[id]}>{label}</InternalLink> : label;
  };
  // From Featured selection, ending participation needs a confirmed featured statement, as the
  // server checks (#738, #770): the unmet point is shown in the row, linked to Featured.
  const featuredUnmet = early ? lifecycle.publicationReadiness.preconditions.find((row) => row.id === 'all_featured' && row.met === false) : undefined;
  return <div className="console-section"><div className="console-section-label" style={{color: 'var(--danger)'}}>{msg('adminconv-danger-label')}</div><div className="danger-zone">
    {!closed && !archived && early && (lifecycle.capabilities.endParticipation || featuredUnmet) && <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-end-participation')}</div><div className="danger-row-desc">{msg('adminconv-end-participation-desc', skipped, early.skippedPhases.length)}</div>{featuredUnmet && <div className="danger-row-desc"><span className="readiness-label">{publicationItem(featuredUnmet.id, featuredUnmet.label, false)}</span> <span className="phase-check-unmet">{msg('adminconv-not-met')}</span></div>}</div><button type="button" className="btn-small btn-danger" disabled={participationEnd.isPending || !lifecycle.capabilities.endParticipation} onClick={() => {if (globalThis.confirm(msg('adminconv-confirm-end-participation', skipped, early.skippedPhases.length))) participationEnd.mutate(early.route);}}>{msg('adminconv-end-participation')}</button></div>}
    {closed ? <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-perm-closed')} · <InternalLink href={`/c/${lifecycle.conversation.slug}/report`} style={{fontWeight: 400, fontSize: 13}}>{msg('adminconv-view-report')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></div><div className="danger-row-desc"><ClosedDescription lifecycle={lifecycle} /></div></div></div> : archived ? null : <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-publish-report')}{lifecycle.capabilities.previewReport && <> · <InternalLink href={`/admin/conversations/${conversationId}/report-preview${early ? `?route=${early.route}` : ''}`} style={{fontWeight: 400, fontSize: 13}}>{msg('adminconv-preview-report-preliminary')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></>}{lifecycle.capabilities.previewReport && cleanup && <> · <InternalLink href={`/admin/conversations/${conversationId}/report-preview?mode=final`} style={{fontWeight: 400, fontSize: 13}}>{msg('adminconv-preview-report-final')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></>}</div>{cleanup ? <div className="danger-row-desc" dangerouslySetInnerHTML={richHtml(msg('adminconv-publish-irrev', reportPath))} /> : <div className="danger-row-desc">{msg(reportWithOpenPhases ? 'adminconv-publish-phases-open' : 'adminconv-publish-unavailable')}</div>}{stuckWithoutInformedVote && <div className="danger-row-desc">{msg('adminconv-report-no-informed-vote')}</div>}</div>{cleanup && lifecycle.capabilities.publish ? <form className="cleanup-publish-form" onSubmit={(event) => {event.preventDefault(); if (globalThis.confirm(msg('adminconv-confirm-publish'))) publication.mutate(confirmed);}}><input type="hidden" name="csrf_token" value={csrfToken} /><ul className="readiness cleanup-readiness">{lifecycle.publicationReadiness.preconditions.map((row) => <li key={row.id}>{row.met === null ? <label><input type="checkbox" checked={confirmed.includes(row.id)} onChange={() => setConfirmed((items) => items.includes(row.id) ? items.filter((item) => item !== row.id) : [...items, row.id])} /> <span className="readiness-label">{publicationItem(row.id, row.label, confirmed.includes(row.id))}</span></label> : <span className="readiness-label">{publicationItem(row.id, row.label, row.met === true)} {row.met ? <span className="readiness-note">({msg('adminconv-met')})</span> : <span className="phase-check-unmet">{msg('adminconv-not-met')}</span>}</span>}</li>)}</ul><button type="submit" className="btn-small btn-danger">{msg('adminconv-publish-report')}</button></form> : <button type="button" className="btn-small btn-danger" disabled>{msg('adminconv-publish-report')}</button>}</div>}
    {siteAdmin && <SiteAdminDangerRows conversationId={conversationId} csrfToken={csrfToken} lifecycle={lifecycle} fail={fail} onArchive={onArchive} archivePending={archivePending} />}
  </div></div>;
}

function SiteAdminDangerRows({conversationId, csrfToken, lifecycle, fail, onArchive, archivePending}: {
  conversationId: number; csrfToken: string; lifecycle: Lifecycle; fail: (error: Error) => void;
  onArchive: (archived: boolean) => void; archivePending: boolean;
}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(adminTerminationQuery(conversationId));
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const deletion = useMutation({
    mutationFn: () => deleteAdminConversation(conversationId, csrfToken),
    onSuccess: () => {
      // This page's consultation is gone: on to the dashboard, which says so. Replaced, so
      // Back does not return to an address that no longer exists.
      void queryClient.invalidateQueries({queryKey: adminCatalogQuery().queryKey});
      navigate('/site-admin', {replace: true, state: {deletedTitle: lifecycle.conversation.title}});
    },
    onError: fail,
  });
  const ids = useId();
  const closed = lifecycle.conversation.status === 'closed';
  const archived = lifecycle.conversation.status === 'archived';
  const deletionReason = data.deletion.state === 'unavailable'
    ? msg('adminconv-delete-unverified')
    : data.deletion.validVoteCount === 0
      ? msg('adminconv-delete-available')
      : archived
        ? msg('adminconv-delete-archived', data.deletion.validVoteCount ?? 0)
        : closed
          ? msg('adminconv-delete-published', data.deletion.validVoteCount ?? 0)
          : msg('adminconv-delete-hasvotes', data.deletion.validVoteCount ?? 0);
  return <>
    <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-delete-title')}</div><div className="danger-row-desc">{msg('adminconv-delete-desc')} {deletionReason}</div></div><form style={{display: 'inline'}} onSubmit={(event) => {event.preventDefault(); if (globalThis.confirm(msg('adminconv-confirm-delete'))) deletion.mutate();}}><input type="hidden" name="csrf_token" value={csrfToken} /><button type="submit" className="btn-small btn-danger" disabled={data.deletion.state !== 'eligible' || deletion.isPending} aria-disabled={data.deletion.state !== 'eligible' || deletion.isPending}>{msg('adminconv-delete-btn')}</button></form></div>
    {archived && lifecycle.capabilities.archive ? <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-reopen-title')}</div><div className="danger-row-desc" id={`${ids}-reopen`}>{msg('adminconv-reopen-desc')}</div></div><button type="button" className="btn-small" aria-describedby={`${ids}-reopen`} disabled={archivePending} onClick={() => {if (globalThis.confirm(msg('adminconv-confirm-reopen'))) onArchive(false);}}>{msg('adminconv-reopen-btn')}</button></div> : data.deletion.state === 'blocked_by_votes' && lifecycle.capabilities.archive ? <div className="danger-row"><div className="danger-row-main"><div className="danger-row-title">{msg('adminconv-archive-title')}</div><div className="danger-row-desc" id={`${ids}-archive`}>{msg('adminconv-archive-desc')}</div></div><button type="button" className="btn-small" aria-describedby={`${ids}-archive`} disabled={archivePending} onClick={() => {if (globalThis.confirm(msg('adminconv-confirm-archive'))) onArchive(true);}}>{msg('adminconv-archive-btn')}</button></div> : null}
  </>;
}

/** For a viewer who cannot move the phase on (a moderator): no readiness list and no
 *  source → target head, only -- when a transition is scheduled -- one plain line saying
 *  which phase comes next and when (owner, 2026-10-09). The same words and the same rule as
 *  the participant notice: a frozen schedule is not announced, as it will not fire. */
function ScheduledTransitionLine({schedule}: {schedule: Lifecycle['schedule']}) {
  const msg = useMessage();
  const dates = useDateFormat();
  if (!schedule.scheduledAt || !schedule.targetKey || schedule.frozen) return null;
  const at = schedule.scheduledAt;
  const when = `<time datetime="${escapeHtml(at)}" title="${escapeHtml(msg('conv-scheduled-tz-title'))}">${escapeHtml(dates.dateTime(at))}</time>`;
  return <p className="muted admin-scheduled-transition" style={{fontSize: 13, marginTop: 6}}
    dangerouslySetInnerHTML={richHtml(msg('conv-scheduled-transition',
      escapeHtml(phaseLabel(msg, schedule.targetKey, schedule.targetLabel)), when))} />;
}

function ScheduleCard({schedule, explore, csrfToken, pending, submit}: {
  schedule: Lifecycle['schedule'];
  explore: boolean;
  csrfToken: string;
  pending: boolean;
  submit: (request: components['schemas']['AdminScheduleRequest']) => void;
}) {
  const msg = useMessage();
  const previousAt = useRef(schedule.scheduledAt);
  const [at, setAt] = useState(utcInput(schedule.scheduledAt));
  const [early, setEarly] = useState(Boolean(schedule.closeStatementsEarly));
  // Reset the draft on a saved, frozen or cancelled schedule. In particular, a
  // second click where Cancel used to be must not resubmit the previous date.
  useLayoutEffect(() => {
    setAt(previousAt.current && !schedule.scheduledAt ? '' : utcInput(schedule.scheduledAt));
    previousAt.current = schedule.scheduledAt;
    setEarly(Boolean(schedule.closeStatementsEarly));
  }, [schedule.scheduledAt, schedule.closeStatementsEarly, schedule.frozen]);

  const {scheduledAt, frozen} = schedule;
  return (
    <div className="schedule-card" style={{marginTop: 14}}>
      <div className="schedule-main">
        <div className="schedule-title">{msg('adminconv-schedule-title', phaseLabel(msg, schedule.targetKey, schedule.targetLabel))}</div>
        <div className="schedule-when">{scheduledAt ? <>
          {new Date(scheduledAt).toISOString().slice(0, 16).replace('T', ' ')} <span className="schedule-utc">UTC</span>
          {' · '}<span className="countdown-mini">{countdown(msg, scheduledAt)}</span>
          {frozen && ` · ${msg('adminconv-frozen')}`}
        </> : msg('adminconv-no-schedule')}</div>
      </div>
      <form className="schedule-actions" onSubmit={event => {
        event.preventDefault();
        if (at && !pending) submit({
          scheduledAt: new Date(`${at}:00Z`).toISOString(), frozen: false,
          ...(explore && early ? {closeStatementsEarly: true} : {}),
        });
      }}>
        <input type="hidden" name="csrf_token" value={csrfToken} />
        <label className="sr-only" htmlFor="scheduled-at">{msg('adminconv-utc-timestamp')}</label>
        <input id="scheduled-at" type="datetime-local" aria-label={msg('adminconv-scheduled-aria')}
          value={at} onChange={event => setAt(event.target.value)} />
        <span className="schedule-utc" aria-hidden="true">UTC</span>
        <button type="submit" className="btn-ghost" disabled={pending || !at}>
          {scheduledAt ? msg('adminconv-edit') : msg('adminconv-set')}
        </button>
        {explore && <label className="schedule-close-statements">
          <input type="checkbox" checked={early} disabled={pending} onChange={event => setEarly(event.target.checked)} />
          {msg('adminconv-schedule-close-statements')}
        </label>}
      </form>
      {scheduledAt && <>
        <button type="button" className="btn-ghost" disabled={pending} onClick={() => submit({
          scheduledAt, frozen: !frozen,
          ...(schedule.closeStatementsEarly ? {closeStatementsEarly: true} : {}),
        })}>{frozen ? msg('adminconv-unfreeze') : msg('adminconv-freeze')}</button>
        <button type="button" className="btn-ghost" disabled={pending}
          onClick={() => submit({scheduledAt: null, frozen: false})}>{msg('common-cancel')}</button>
      </>}
    </div>
  );
}

export function AdminLifecyclePage({conversationId, csrfToken}: {conversationId: number; csrfToken: string}) {
  useRedesignStyles();
  const msg = useMessage();
  const queryClient = useQueryClient();
  const lifecycleOptions = adminLifecycleQuery(conversationId);
  const settingsOptions = adminSettingsQuery(conversationId);
  const rolesOptions = adminRoleRosterQuery(conversationId);
  const {data} = useSuspenseQuery(lifecycleOptions);
  const {data: settings} = useSuspenseQuery(settingsOptions);
  const {data: roles} = useSuspenseQuery(rolesOptions);
  const [advanced, setAdvanced] = useState(false);
  const [phaseChecks, setPhaseChecks] = useState<string[]>([]);
  // The advanced checkboxes follow the server: when the active phases change (a move, a
  // schedule, another tab), ticks made against the old ones go, or the next "Save phases"
  // would overwrite what the server holds.
  const activeKeys = data.phase.advancedControls.filter((row) => row.active).map((row) => row.key);
  const [ticks, setTicks] = useState({from: activeKeys, keys: activeKeys});
  if (ticks.from.join() !== activeKeys.join()) setTicks({from: activeKeys, keys: activeKeys});
  const advancedKeys = ticks.keys;
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismissToast = useCallback(() => setToast(null), []);
  // Archive and reopen change only a status word and a row, so a screen reader hears the
  // new status; no toast, the page stays quiet.
  const announcer = useAnnouncer();
  function notify(category: LegacyToastMessage['category'], text: string) {setToast({id: Date.now(), category, message: text});}
  function fail(error: Error) {notify('error', message(msg, error));}
  function setLifecycle(lifecycle: Lifecycle) {
    queryClient.setQueryData(lifecycleOptions.queryKey, lifecycle);
    void queryClient.invalidateQueries({queryKey: adminActivityQuery(conversationId).queryKey});
  }
  function refreshSupporting() {void queryClient.invalidateQueries({queryKey: settingsOptions.queryKey}); void queryClient.invalidateQueries({queryKey: rolesOptions.queryKey}); void queryClient.invalidateQueries({queryKey: lifecycleOptions.queryKey}); void queryClient.invalidateQueries({queryKey: staffReminderQuery(conversationId).queryKey});}

  // The page sends the phase it shows (#346): when the consultation has moved since (a
  // schedule fired, someone else moved it), the server answers transition_conflict and
  // nothing changes. The page says so and reads where the consultation stands now.
  function phaseRefused(error: Error) {
    if (error instanceof ApiContractError && error.code === 'transition_conflict') {
      setPhaseChecks([]);
      notify('error', msg('adminconv-phase-already-moved'));
      void queryClient.invalidateQueries({queryKey: lifecycleOptions.queryKey});
      return;
    }
    fail(error);
  }
  const phaseMutation = useMutation({mutationFn: (sourcePhase: string) => putAdminPhase(conversationId, {confirmedPreconditionIds: phaseChecks, sourcePhase}, csrfToken), onSuccess: (result) => {setLifecycle(result.lifecycle); setPhaseChecks([]); const receipt = phaseTransitionToast(msg, result.transition); notify(receipt.category, receipt.message);}, onError: phaseRefused});
  const pauseMutation = useMutation({mutationFn: () => putAdminPause(conversationId, {paused: data.conversation.status !== 'paused'}, csrfToken), onSuccess: (result) => setLifecycle(result.lifecycle), onError: fail});
  const archiveMutation = useMutation({
    mutationFn: (archived: boolean) => putAdminArchive(conversationId, {archived}, csrfToken),
    onSuccess: (result, archived) => {
      setLifecycle(result.lifecycle);
      setPhaseChecks([]);
      announcer.announce(msg(archived ? 'admin-status-archived' : 'adminconv-status-active'));
      void queryClient.invalidateQueries({queryKey: adminCatalogQuery().queryKey});
      void queryClient.invalidateQueries({queryKey: conversationLaneQuery('real').queryKey});
      void queryClient.invalidateQueries({queryKey: conversationLaneQuery('demo').queryKey});
    },
    // A refusal (409: closed in the meantime) re-reads what the server holds.
    onError: (error) => {fail(error); void queryClient.invalidateQueries({queryKey: lifecycleOptions.queryKey});},
  });
  // A cancel that changed nothing found no schedule left: it had run, or someone else
  // cleared it. Say so, or the controls just empty out. The note belongs to the phase it was
  // said in: it goes once the phase moves on or a schedule is set again.
  const [nothingToCancelAt, setNothingToCancelAt] = useState<number | null>(null);
  const scheduleMutation = useMutation({mutationFn: (body: components['schemas']['AdminScheduleRequest']) => putAdminSchedule(conversationId, body, csrfToken), onMutate: () => setNothingToCancelAt(null), onSuccess: (result, body) => {
    setLifecycle(result.lifecycle);
    if (body.scheduledAt === null && !result.changed) {
      setNothingToCancelAt(result.lifecycle.phase.currentIndex);
      announcer.announce(msg('adminconv-schedule-nothing-to-cancel'));
    }
  },
  // A refusal (409: the phase moved on, or the consultation was archived) re-reads what the
  // server holds, so the card does not stay stale.
  onError: (error) => {fail(error); void queryClient.invalidateQueries({queryKey: lifecycleOptions.queryKey});}});
  const phasesMutation = useMutation({mutationFn: () => putAdminPhases(conversationId, {activeKeys: advancedKeys, sourceActiveKeys: ticks.from}, csrfToken), onSuccess: (result) => {setLifecycle(result.lifecycle); if (!result.visibilitySynced) notify('error', msg('flash-phases-saved-sync-failed'));}, onError: phaseRefused});
  const initialization = useMutation({mutationFn: () => createAdminPhase6Initialization(conversationId, csrfToken), onSuccess: (result) => setLifecycle(result.lifecycle), onError: fail});

  const isAdmin = data.capabilities.useAdvancedPhases;
  const canOrganize = data.capabilities.editSettings;
  const isArchived = data.conversation.status === 'archived';
  const isActive = data.conversation.status !== 'archived' && data.conversation.status !== 'closed';
  const current = data.phase.steps[data.phase.currentIndex]!;
  const transition = data.phase.transition;
  const unmet = transition?.preconditions.filter((row) => row.met === false).length ?? 0;
  const allChecked = Boolean(transition) && transition!.preconditions.every((row) => phaseChecks.includes(row.id));

  return <AdminShell
    announcer={announcer}
    title={msg('adminconv-doc-title', data.conversation.title)}
    data={data}
    gatingType={settings.conversation.gatingType}
    section="overview"
    toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
  >
    <div className="console">
      <div className="console-head"><h1 className="console-title">{data.conversation.title}</h1><span className={`status-pill status-pill--${!isActive ? 'closed' : data.conversation.status === 'paused' ? 'paused' : data.conversation.status === 'scheduled' ? 'scheduled' : 'active'}`}><span className="status-pill-dot" />{isArchived ? msg('admin-status-archived') : !isActive ? msg('adminconv-status-closed') : data.conversation.status === 'paused' ? msg('adminconv-status-paused') : data.conversation.status === 'scheduled' ? msg('adminconv-status-scheduled') : msg('adminconv-status-active')}</span></div>
      <p className="console-sub"><code>/c/{data.conversation.slug}</code> &nbsp;·&nbsp; {accessPolicyLabel(msg, data.conversation.accessPolicy)} &nbsp;·&nbsp; {msg('adminconv-joined', data.counts.participants)}</p>

      <div className="console-section" id="phaseControl" data-mode={advanced ? 'advanced' : 'simple'}><div className="phase-hero"><div className="phase-hero-top"><span className="phase-now-kicker">{msg('adminconv-phase-control')}</span></div>
        <ol className="journey phase-stepper" aria-label={msg('adminconv-journey-aria')}>{data.phase.steps.map((step, index) => {const active = step.state === 'current'; const done = data.phase.linear && step.state === 'completed'; return <li key={step.key} className={`journey-step${active ? ' journey-step--current' : done ? ' journey-step--done' : ''}`} aria-current={active ? 'step' : undefined}><span className="journey-dot">{done ? '✓' : index + 1}</span><span className="journey-label">{phaseLabel(msg, step.key, step.label)}</span><span className="sr-only">{active ? msg('adminconv-step-current') : done ? msg('adminconv-step-completed') : msg('adminconv-step-upcoming')}</span></li>;})}</ol>
        {isAdmin && <div className="mode-switch-row"><span className="mode-switch" role="group" aria-label={msg('adminconv-mode-aria')}><button type="button" className="pc-guided" aria-pressed={!advanced} aria-controls="phaseControl" onClick={() => setAdvanced(false)}>{msg('adminconv-mode-simple')}</button><button type="button" className="pc-advanced mode-adv" aria-pressed={advanced} aria-controls="phaseControl" onClick={() => setAdvanced(true)}>{msg('adminconv-mode-advanced')}</button></span></div>}
        <div className="phase-hero-body">{data.phase.linear ? <><div className="phase-now-head"><span className="phase-now-kicker">{msg('adminconv-you-are-in-phase', data.phase.currentIndex + 1, data.phase.steps.length)}</span></div><div className="phase-now-head" style={{marginTop: 2}}><span className="phase-now-name">{phaseLabel(msg, current.key, current.label)}</span>{current.key === 'public_results' && <span className={`status-pill status-pill--${data.conversation.closedAt ? 'closed' : 'paused'}`}><span className="status-pill-dot" />{data.conversation.closedAt ? msg('adminconv-status-published') : msg('adminconv-status-unpublished')}</span>}</div><p className="phase-now-desc">{current.key === 'public_results' && data.conversation.closedAt ? msg('adminconv-phase-desc-published') : phaseEffect(msg, current.key, current.effect)}</p></> : <><div className="phase-now-head"><span className="phase-now-kicker">{msg('adminconv-multiple-active')}</span></div><div className="phase-now-head" style={{marginTop: 2}}><span className="phase-now-name">{data.statistics.groups.map((group) => group.label).join(' + ')}</span></div><p className="phase-now-desc">{msg('adminconv-several-open')}{data.statistics.groups.some((group) => group.tiles.length) && ` ${msg('adminconv-stats-below')}`}</p></>}<PhaseStatistics data={data} /></div>
        {isAdmin && isActive && <div className="phase-foot phase-pause-row"><form style={{display: 'inline'}} onSubmit={(event) => {event.preventDefault(); pauseMutation.mutate();}}><input type="hidden" name="csrf_token" value={csrfToken} /><button type="submit" className={`btn-small ${data.conversation.status === 'paused' ? 'btn-approve' : 'btn-pause'}`}>{data.conversation.status === 'paused' ? msg('adminconv-resume') : msg('adminconv-pause')}</button></form>{data.conversation.status === 'paused' ? <span className="muted" style={{fontSize: 13}} dangerouslySetInnerHTML={richHtml(msg('adminconv-paused-note'))} /> : <span className="muted" style={{fontSize: 13}}>{msg('adminconv-pause-note')}</span>}</div>}
      </div>

      <div className="mode-guided-part">{transition ? canOrganize ? <><div className="phase-foot"><div className={`phase-foot-ready ${unmet ? 'phase-foot-ready--wait' : 'phase-foot-ready--go'}`}><span className="phase-foot-ready-icon" aria-hidden="true">{unmet ? '!' : '✓'}</span><span>{unmet ? msg('adminconv-readiness-unmet', unmet, phaseLabel(msg, transition.target.key, transition.target.label)) : msg('adminconv-no-blocking', phaseLabel(msg, transition.target.key, transition.target.label))}</span></div></div><div className="moveon phase-move-box"><div className="moveon-head"><span className="moveon-from">{phaseLabel(msg, transition.source.key, transition.source.label)}</span><span className="moveon-arrow dir-glyph" aria-hidden="true">→</span><span>{phaseLabel(msg, transition.target.key, transition.target.label)}</span></div><div className="moveon-body"><ul className="consequence"><li><span className="consequence-tag consequence-tag--opens">{msg('adminconv-tag-opens')}</span><span>{phaseEffect(msg, transition.target.key, transition.consequence.opens)}</span></li>{transition.consequence.closes && <li><span className="consequence-tag consequence-tag--closes">{msg('adminconv-tag-closes')}</span><span>{phaseEffect(msg, transition.source.key, transition.consequence.closes)}</span></li>}<li><span className="consequence-tag" style={{background: 'var(--surface2)', color: 'var(--muted)'}}>{msg('adminconv-tag-undo')}</span><span>{msg('adminconv-undo-text')}</span></li></ul><div className="console-section-label" style={{marginBottom: 8}}>{msg('adminconv-readiness-label')}</div><form className="phase-move-form" onSubmit={(event) => {event.preventDefault(); phaseMutation.mutate(transition.source.key);}}><input type="hidden" name="csrf_token" value={csrfToken} /><ul className="readiness">{transition.preconditions.map((row) => <li key={row.id}><label><input type="checkbox" className="phase-move-check moveon-check" checked={phaseChecks.includes(row.id)} onChange={() => setPhaseChecks((items) => items.includes(row.id) ? items.filter((item) => item !== row.id) : [...items, row.id])} /><span className="readiness-label">{readinessLabel(msg, row.id, row.label)} {row.met === true && <span className="readiness-note">({row.note || msg('adminconv-met')})</span>}{row.met === false && <><span className="phase-check-unmet"><span aria-hidden="true">✗</span> {msg('adminconv-not-met')}</span>{row.note && <span className="readiness-note">({row.note})</span>}</>}</span></label></li>)}</ul><p className="phase-move-hint moveon-hint muted">{msg('adminconv-move-hint')}</p><div className="move-on-actions">
          <button type="submit" className="rd-btn-primary phase-move-submit" disabled={unmet > 0 || !allChecked}>{msg('adminconv-move-on-to', phaseLabel(msg, transition.target.key, transition.target.label))}</button>
          {isAdmin && data.capabilities.previewReport && <InternalLink href={`/admin/conversations/${conversationId}/report-preview?view=participant${data.phase.steps.some((step) => step.key === 'informed_voting') ? '' : '&mode=final'}`}>{msg('adminconv-preview-move')}</InternalLink>}
        </div></form>{transition.showPauseGuidance && <p className="muted" style={{fontSize: 12, marginTop: 10}}>{msg('adminconv-need-time')}</p>}</div></div></> : <><p className="muted" style={{fontSize: 13, marginTop: 14}}>{msg('adminconv-only-organizer')}</p><ScheduledTransitionLine schedule={data.schedule} /></> : !data.phase.linear ? <p className="muted" style={{marginTop: 14, fontSize: 13}}><span aria-hidden="true">⚠️</span> {msg('adminconv-custom-state')} {isAdmin ? msg('adminconv-use-advanced') : msg('adminconv-admin-can-adjust')}</p> : <p className="muted" style={{marginTop: 14, fontSize: 13}} dangerouslySetInnerHTML={richHtml(msg(data.conversation.closedAt ? 'adminconv-report-published-note' : 'adminconv-report-unpublished-note'))} />}
        {canOrganize && data.schedule.canSchedule && (
          <ScheduleCard schedule={data.schedule} explore={transition?.source.key === 'submission'}
            csrfToken={csrfToken} pending={scheduleMutation.isPending} submit={scheduleMutation.mutate} />
        )}
        {canOrganize && transition && !data.schedule.canSchedule && <div className="locked-control" style={{marginTop: 14}}><strong>{msg('adminconv-scheduling-unavailable')}</strong><span className="locked-why">{msg('adminconv-scheduling-why')}</span></div>}
        {nothingToCancelAt === data.phase.currentIndex && !data.schedule.scheduledAt && <p className="muted" style={{fontSize: 13, marginTop: 6}}>{msg('adminconv-schedule-nothing-to-cancel')}</p>}
      </div>

      {isAdmin && <div className="mode-advanced-part"><div className="box-adv-note"><span aria-hidden="true">⚠️</span><span dangerouslySetInnerHTML={richHtml(msg('adminconv-advanced-note'))} /></div><form className="phases-form" style={{flexWrap: 'wrap', gap: '.75rem', marginTop: '.75rem'}} onSubmit={(event) => {event.preventDefault(); phasesMutation.mutate();}}><input type="hidden" name="csrf_token" value={csrfToken} />{data.phase.advancedControls.map((row) => <label key={row.key}><input type="checkbox" checked={advancedKeys.includes(row.key)} onChange={() => setTicks(({from, keys}) => ({from, keys: keys.includes(row.key) ? keys.filter((item) => item !== row.key) : [...keys, row.key]}))} /> {advancedPhaseLabel(msg, row.key, row.label)}</label>)}<button type="submit" className="btn-small phases-save">{msg('adminconv-save-phases')}</button></form>{data.phase.activeKeys.includes('informed_voting') && <div style={{marginTop: '1rem'}}><div className="console-section-label">{msg('adminconv-p6-setup-label')}</div>{data.phase.phase6Setup?.polisConversationId ? <p style={{fontSize: 13}}>{msg('adminconv-p6-conv')} <code>{data.phase.phase6Setup.polisConversationId}</code> · {msg('adminconv-p6-seeded', data.phase.phase6Setup.seededStatementCount, data.phase.phase6Setup.confirmedStatementCount)}</p> : <><p style={{fontSize: 13, marginBottom: '.5rem'}}>{msg('adminconv-p6-not-init')}</p><form onSubmit={(event) => {event.preventDefault(); initialization.mutate();}}><button type="submit" className="btn-small">{msg('adminconv-p6-init-btn')}</button></form></>}</div>}</div>}
      </div>

      {canOrganize && <AdminActivity conversationId={conversationId} />}
      <RoleSection conversationId={conversationId} csrfToken={csrfToken} roster={roles} refresh={refreshSupporting} fail={fail} />
      {canOrganize && <ConfigurationSection settings={settings} />}
      {isAdmin && <AdminStaffReminder conversationId={conversationId} csrfToken={csrfToken} />}
      {isAdmin && <AdminParticipantReminder conversationId={conversationId} csrfToken={csrfToken} />}
      {isAdmin && <AdminUpdatesDownload conversationId={conversationId} csrfToken={csrfToken} />}
      {(isAdmin || (canOrganize && data.conversation.status !== 'archived')) && <DangerSection conversationId={conversationId} csrfToken={csrfToken} lifecycle={data} siteAdmin={isAdmin} fail={fail} onArchive={(archived) => archiveMutation.mutate(archived)} archivePending={archiveMutation.isPending} onPublished={setLifecycle} onMovedOn={() => {notify('error', msg('adminconv-phase-already-moved')); void queryClient.invalidateQueries({queryKey: lifecycleOptions.queryKey});}} />}
    </div>
  </AdminShell>;
}
