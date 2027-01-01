import type {QueryClient} from '@tanstack/react-query';

import {
  adminFeaturedWorkspaceQuery, adminFlagQueueQuery, adminStatementWorkspaceQuery,
  argumentMappingQuery, conversationAboutQuery, conversationOutputQuery, exploreStateQuery,
  informedVotingQuery, intermediateResultsQuery, moderationLogQuery, reasonsQuery, resultsReportQuery,
} from '../../api/queries';

/** All live views of a correction or moderation decision. Never show a stale copy
 *  while loading a new route. Dated report versions keep their published wording. */
export function refreshContent(client: QueryClient, conversationId: number, slug: string,
  {updatedStatements = false} = {}) {
  const keys = [
    adminFeaturedWorkspaceQuery(conversationId), adminFlagQueueQuery(conversationId),
    conversationAboutQuery(slug), moderationLogQuery(slug), exploreStateQuery(slug),
    informedVotingQuery(slug), argumentMappingQuery(slug), reasonsQuery(slug), intermediateResultsQuery(slug),
    conversationOutputQuery(slug, 'argument-map'), resultsReportQuery(slug),
    {queryKey: ['admin-report-preview', conversationId]}, {queryKey: ['admin-audit', conversationId]},
  ];
  // A move between moderation lists already updated both pages in place.
  if (!updatedStatements) keys.push(adminStatementWorkspaceQuery(conversationId));
  for (const {queryKey} of keys) {
    client.removeQueries({queryKey, type: 'inactive'});
    void client.invalidateQueries({queryKey, type: 'active'});
  }
}
