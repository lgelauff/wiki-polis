import {useQuery} from '@tanstack/react-query';
import {Navigate, useLocation} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import {adminReportPreviewQuery, type AdminReportPreview} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';
import {InternalLink} from '../../internal-link';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {LegacyShell} from '../legacy/legacy-shell';

/** The server's 409 for a preview it will not build now: a `?route=` that is no longer the
 *  route publishing early would set, or `?mode=final` while Publish is not offered (#738).
 *  The link was right when the console made it; the consultation has moved on since. */
function isPreviewUnavailable(error: unknown): boolean {
  return error instanceof ApiContractError && error.code === 'conflict';
}

/** What the page says instead of a preview it cannot show, with the way back to the
 *  consultation's console page, where the links are made afresh. */
function PreviewUnavailable({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  return (
    <LegacyShell title={`${msg('adminconv-preview-unavailable')} — Proto`}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <p role="alert" style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 1.5rem'}}>{msg('adminconv-preview-unavailable')}</p>
        <InternalLink href={`/admin/conversations/${conversationId}`}>{msg('admin-shell-overview')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink>
      </div>
    </LegacyShell>
  );
}

/** A site admin's or organizer's preview of the results report, in any phase until publication. It renders
 *  the report page itself; the server marks the data `publication: 'preview'`, which puts the
 *  banner and the Preview badge on it. Opening it publishes nothing. Like the report, it has
 *  the participant-facing header, not the admin console's. Once the report is published there
 *  is nothing to preview, so the page goes to the published report. */
export function AdminReportPreviewPage({conversationId}: {conversationId: number}) {
  // Not suspense: see adminReportPreviewQuery. Errors (401, 403) still reach the admin
  // access boundary; while loading, the page shows nothing, as a suspended page does.
  // A 409 does not: the boundary rethrows what it does not know, and with no boundary
  // above it the whole page went blank (production, 2026-12-21). It is said here instead.
  // `?route=` previews the shorter route that publishing early would set (#738).
  // `?mode=final` is the final report preview: what Publish would publish now (#738).
  const params = new URLSearchParams(useLocation().search);
  const route = params.get('route') ?? undefined;
  const mode = params.get('mode') === 'final' ? 'final' : undefined;
  const {data, error} = useQuery({
    ...adminReportPreviewQuery(conversationId, route, mode),
    throwOnError: (failure) => !isPreviewUnavailable(failure),
  });
  if (isPreviewUnavailable(error)) return <PreviewUnavailable conversationId={conversationId} />;
  if (!data) return null;
  if (data.state === 'published') return <Navigate replace to={data.reportPath} />;
  return <FinalReportLegacyPage report={data.report} previewControls={<PreviewVersions report={data.report} />} />;
}

type PreviewReport = Extract<AdminReportPreview, {state: 'preview'}>['report'];

/** #734: when participants see the version shown, and, for site admins where a final
 *  version can be built, links to switch between the preliminary and the final version.
 *  The server sends the switch links only to site admins. */
function PreviewVersions({report}: {report: PreviewReport}) {
  const msg = useMessage();
  const final = report.notPublished === true;
  const status = report.previewStatus;
  const seen = final ? msg('report-preview-seen-at-close')
    : status?.participantsSee === 'now' ? msg('report-preview-seen-now')
    : status?.participantsSee === 'fromPhase' ? msg('report-preview-seen-from', phaseLabel(msg, status.phase))
    : status?.participantsSee === 'never' ? msg('report-preview-seen-never')
    : null;
  const {previewPreliminary, previewFinal} = report.links;
  return <>
    {previewPreliminary && previewFinal && <nav className="report-preview-versions" aria-label={msg('report-preview-version-aria')}>
      <InternalLink href={previewPreliminary} aria-current={final ? undefined : 'page'}>{msg('report-preview-version-preliminary')}</InternalLink>
      <InternalLink href={previewFinal} aria-current={final ? 'page' : undefined}>{msg('report-preview-version-final')}</InternalLink>
    </nav>}
    {seen && <p className="report-preview-seen">{seen}</p>}
  </>;
}
