import {useState} from 'react';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {useLocation, useParams} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import {resultsReportQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {PreliminaryResults} from '../legacy/preliminary-results-panel';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {ResultsAccessBoundary} from './results-access-boundary';

/** The server says this reader may not see the report, or that it is not open. Any other
 *  failure (a lost connection, a restart) says nothing about the reader. */
const refusesReader = (error: unknown) => error instanceof ApiContractError
  && [401, 403, 404, 409].includes(error.status ?? 0);

function ResultsPage({slug, versionId, anonymous}: {
  slug: string; versionId: number | null; anonymous: boolean;
}) {
  const msg = useMessage();
  // The cache can still hold a prior reader's copy: show nothing until the server has
  // answered for this visit. Later rechecks, on every return to the tab, keep the page with
  // its open sections, unless the server refuses this reader.
  const options = resultsReportQuery(slug, anonymous, versionId);
  const client = useQueryClient();
  const [cached] = useState(() => client.getQueryState(options.queryKey)?.dataUpdateCount ?? 0);
  const view = useQuery({...options, throwOnError: (error, query) =>
    query.state.dataUpdateCount === cached || refusesReader(error)});
  if (!view.data || !view.isFetchedAfterMount) return <p role="status">{msg('common-loading')}</p>;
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
  const versionId = Number.isSafeInteger(version) && version > 0 ? version : null;
  return <ResultsAccessBoundary slug={slug}>
    <ResultsPage key={`${slug}:${versionId}:${anonymous}`} slug={slug} versionId={versionId} anonymous={anonymous} />
  </ResultsAccessBoundary>;
}
