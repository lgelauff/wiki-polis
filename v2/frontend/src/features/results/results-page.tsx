import {useSuspenseQuery} from '@tanstack/react-query';
import {useLocation, useParams} from 'react-router-dom';

import {resultsReportQuery, resultsReportVersionQuery} from '../../api/queries';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {ResultsAccessBoundary} from './results-access-boundary';

export function ResultsPage({slug, anonymous = false}: {slug: string; anonymous?: boolean}) {
  const {data} = useSuspenseQuery(resultsReportQuery(slug, anonymous));
  return data.publication === 'preliminary'
    ? <ConversationWorkspacePage initialTab="p6-results" />
    : <FinalReportLegacyPage report={data} anonymous={anonymous} />;
}

/** One stored version of the published report (#766): `?version=<id>`. */
function ResultsVersionPage({slug, versionId, anonymous}: {slug: string; versionId: number; anonymous: boolean}) {
  const {data} = useSuspenseQuery(resultsReportVersionQuery(slug, versionId, anonymous));
  return <FinalReportLegacyPage report={data} anonymous={anonymous} />;
}

export function ResultsRoute() {
  const {slug = ''} = useParams();
  // Not useSearchParams: it brings a third-party polyfill URL into the bundle.
  const params = new URLSearchParams(useLocation().search);
  const version = Number(params.get('version'));
  const anonymous = params.get('anon') === '1';
  return <ResultsAccessBoundary slug={slug}>
    {Number.isInteger(version) && version > 0
      ? <ResultsVersionPage slug={slug} versionId={version} anonymous={anonymous} />
      : <ResultsPage slug={slug} anonymous={anonymous} />}
  </ResultsAccessBoundary>;
}
