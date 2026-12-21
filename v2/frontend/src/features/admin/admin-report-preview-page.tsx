import {useQuery} from '@tanstack/react-query';
import {Navigate, useLocation} from 'react-router-dom';

import {adminReportPreviewQuery} from '../../api/queries';
import {FinalReportLegacyPage} from '../legacy/final-report-page';

/** A site admin's or organizer's preview of the results report, in any phase until publication. It renders
 *  the report page itself; the server marks the data `publication: 'preview'`, which puts the
 *  banner and the Preview badge on it. Opening it publishes nothing. Like the report, it has
 *  the participant-facing header, not the admin console's. Once the report is published there
 *  is nothing to preview, so the page goes to the published report. */
export function AdminReportPreviewPage({conversationId}: {conversationId: number}) {
  // Not suspense: see adminReportPreviewQuery. Errors (401, 403) still reach the admin
  // access boundary; while loading, the page shows nothing, as a suspended page does.
  // `?route=` previews the shorter route that publishing early would set (#738).
  // `?mode=final` is the final report preview: what Publish would publish now (#738).
  const params = new URLSearchParams(useLocation().search);
  const route = params.get('route') ?? undefined;
  const mode = params.get('mode') === 'final' ? 'final' : undefined;
  const {data} = useQuery({...adminReportPreviewQuery(conversationId, route, mode), throwOnError: true});
  if (!data) return null;
  if (data.state === 'published') return <Navigate replace to={data.reportPath} />;
  return <FinalReportLegacyPage report={data.report} />;
}
