import {useSuspenseQuery} from '@tanstack/react-query';
import {useParams} from 'react-router-dom';

import {resultsReportQuery} from '../../api/queries';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {ResultsAccessBoundary} from './results-access-boundary';

export function ResultsPage({slug}: {slug: string}) {
  const {data} = useSuspenseQuery(resultsReportQuery(slug));
  return data.publication === 'preliminary'
    ? <ConversationWorkspacePage initialTab="p6-results" />
    : <FinalReportLegacyPage report={data} />;
}

export function ResultsRoute() {
  const {slug = ''} = useParams();
  return <ResultsAccessBoundary slug={slug}>
    <ResultsPage slug={slug} />
  </ResultsAccessBoundary>;
}
