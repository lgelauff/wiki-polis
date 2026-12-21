import {useSuspenseQuery} from '@tanstack/react-query';
import {useLocation, useParams} from 'react-router-dom';

import {resultsReportQuery, resultsReportVersionQuery} from '../../api/queries';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {ResultsAccessBoundary} from './results-access-boundary';

export function ResultsPage({slug}: {slug: string}) {
  const {data} = useSuspenseQuery(resultsReportQuery(slug));
  return data.publication === 'preliminary'
    ? <ConversationWorkspacePage initialTab="p6-results" />
    : <FinalReportLegacyPage report={data} />;
}

/** One stored version of the published report (#759), for site admins: `?version=<id>`. */
function ResultsVersionPage({slug, versionId}: {slug: string; versionId: number}) {
  const {data} = useSuspenseQuery(resultsReportVersionQuery(slug, versionId));
  return <FinalReportLegacyPage report={data} />;
}

export function ResultsRoute() {
  const {slug = ''} = useParams();
  // Not useSearchParams: it brings a third-party polyfill URL into the bundle.
  const version = Number(new URLSearchParams(useLocation().search).get('version'));
  return <ResultsAccessBoundary slug={slug}>
    {Number.isInteger(version) && version > 0
      ? <ResultsVersionPage slug={slug} versionId={version} />
      : <ResultsPage slug={slug} />}
  </ResultsAccessBoundary>;
}
