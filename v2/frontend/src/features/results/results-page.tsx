import {useQuery} from '@tanstack/react-query';
import {useLocation, useParams} from 'react-router-dom';

import {resultsReportQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {PreliminaryResults} from '../legacy/preliminary-results-panel';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {ResultsAccessBoundary} from './results-access-boundary';

function ResultsPage({slug, versionId, anonymous}: {
  slug: string; versionId: number | null; anonymous: boolean;
}) {
  const msg = useMessage();
  // Suspense retains a prior reader's copy for at least one second. Hide old
  // results while rechecking access, including on a failed refresh.
  const options = resultsReportQuery(slug, anonymous, versionId);
  const view = useQuery({...options, throwOnError: true});
  if (!view.data || view.fetchStatus !== 'idle') return <p role="status">{msg('common-loading')}</p>;
  return view.data.publication === 'preliminary'
    ? <ConversationWorkspacePage initialTab="p6-results" preliminaryResults={<PreliminaryResults data={view.data} />} />
    : <FinalReportLegacyPage report={view.data} anonymous={anonymous} />;
}

export function ResultsRoute() {
  const {slug = ''} = useParams();
  // Not useSearchParams: it brings a third-party polyfill URL into the bundle.
  const params = new URLSearchParams(useLocation().search);
  const version = Number(params.get('version'));
  const anonymous = params.get('anon') === '1';
  return <ResultsAccessBoundary slug={slug}>
    <ResultsPage slug={slug} versionId={Number.isSafeInteger(version) && version > 0 ? version : null}
      anonymous={anonymous} />
  </ResultsAccessBoundary>;
}
