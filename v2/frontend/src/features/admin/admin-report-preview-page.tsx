import {useQuery} from '@tanstack/react-query';
import {Navigate, useLocation} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import {adminReportPreviewQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import type {components} from '../../api/schema';
import {PreliminaryResults} from '../legacy/preliminary-results-panel';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {LegacyShell} from '../legacy/legacy-shell';

/** The server's 409 for a preview it will not build now: a `?route=` that is no longer the
 *  route End participation would set, or `?mode=final` while Publish is not offered (#738).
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

type Visibility = NonNullable<components['schemas']['ResultsReport']['participantVisibility']>;

function ParticipantViews({conversationId, visibility}: {conversationId: number; visibility: Visibility | undefined}) {
  const msg = useMessage();
  const base = `/admin/conversations/${conversationId}/report-preview?view=participant`;
  const status: Record<Visibility, string> = {
    visible: msg('adminconv-preview-visible'),
    after_informed: msg('adminconv-preview-after-informed'),
    publication: msg('adminconv-preview-at-publication'),
    skipped: msg('adminconv-preview-skipped'),
  };
  return <section className="participant-previews" aria-label={msg('adminconv-preview-versions')}>
    <nav aria-label={msg('adminconv-preview-versions')}>
      <strong>{msg('adminconv-preview-versions')}</strong>
      <InternalLink href={base} aria-current={visibility && visibility !== 'publication' ? 'page' : undefined}>
        {msg('adminconv-preview-preliminary')}
      </InternalLink>
      <InternalLink href={`${base}&mode=final`} aria-current={visibility === 'publication' ? 'page' : undefined}>
        {msg('adminconv-preview-final')}
      </InternalLink>
    </nav>
    {visibility && <p role="status">{status[visibility]}</p>}
  </section>;
}

/** A site admin's or organizer's preview of the results report, in any phase until publication. It renders
 *  the report page itself; the server marks the data `publication: 'preview'`, which puts the
 *  banner and the Preview badge on it. Opening it publishes nothing. Like the report, it has
 *  the participant-facing header, not the admin console's. Once the report is published there
 *  is nothing to preview, so the page goes to the published report. */
export function AdminReportPreviewPage({conversationId, siteAdmin = false}: {conversationId: number; siteAdmin?: boolean}) {
  // Not suspense: see adminReportPreviewQuery. Errors (401, 403) still reach the admin
  // access boundary; while loading, the page shows nothing, as a suspended page does.
  // A 409 does not: the boundary rethrows what it does not know, and with no boundary
  // above it the whole page went blank (production, 2026-12-21). It is said here instead.
  // `?route=` previews the shorter route that End participation would set (#738).
  // `?mode=final` is the final report preview: what Publish would publish now (#738).
  const params = new URLSearchParams(useLocation().search);
  const view = params.get('view') === 'participant' ? 'participant' : undefined;
  const route = params.get('route') ?? undefined;
  const mode = params.get('mode') === 'final' ? 'final' : undefined;
  const {data, error} = useQuery({
    ...adminReportPreviewQuery(conversationId, route, mode, view),
    throwOnError: (failure) => !isPreviewUnavailable(failure),
  });
  if (isPreviewUnavailable(error)) return <PreviewUnavailable conversationId={conversationId} />;
  if (!data) return null;
  if (data.state === 'published') return <Navigate replace to={data.reportPath} />;
  const controls = siteAdmin && <ParticipantViews conversationId={conversationId} visibility={data.report.participantVisibility} />;
  if (data.report.publication === 'preliminary') {
    return <LegacyShell title={data.report.title}>
      <div className="container report-page" style={{maxWidth: 800}}>
        {controls}
        <InternalLink href={data.report.links.conversation}>{data.report.title}</InternalLink>
        <PreliminaryResults data={data.report} />
      </div>
    </LegacyShell>;
  }
  return <FinalReportLegacyPage report={data.report} previewControls={controls} />;
}
