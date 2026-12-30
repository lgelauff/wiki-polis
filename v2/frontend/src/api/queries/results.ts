import {queryOptions} from '@tanstack/react-query';

import type {components} from '../schema';
import {api, requireApiData} from '../client';

export const informedVotingQuery = (slug: string) => queryOptions({
  queryKey: ['informed-voting', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/informed-voting', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

export const intermediateResultsQuery = (slug: string) => queryOptions({
  queryKey: ['intermediate-results', slug],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/conversations/{slug}/intermediate-results', {
      params: {path: {slug}}, signal, cache: 'no-store',
    }))
  ).data,
  gcTime: 0,
  staleTime: 0,
});

export async function putInformedVote(
  slug: string,
  featuredStatementId: number,
  body: components['schemas']['InformedVoteRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT(
      '/conversations/{slug}/featured-statements/{featuredStatementId}/informed-vote',
      {
        params: {path: {slug, featuredStatementId}},
        body,
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

/** Dated and current reports share the same access checks on every visit.
 *  Even a frozen report's audience, version status and PDF link may change. */
export const resultsReportQuery = (
  slug: string, anonymous = false, versionId: number | null = null,
) => queryOptions({
  queryKey: versionId !== null ? ['results-report-version', slug, versionId, anonymous]
    : anonymous ? ['results-report', slug, 'anonymous'] : ['results-report', slug],
  queryFn: async ({signal}) => {
    const query = anonymous ? {anon: 1 as const} : {};
    const request = versionId === null
      ? api.GET('/conversations/{slug}/results', {
          params: {path: {slug}, query}, signal, cache: 'no-store',
        })
      : api.GET('/conversations/{slug}/results/versions/{versionId}', {
          params: {path: {slug, versionId}, query}, signal, cache: 'no-store',
        });
    return (await requireApiData(request)).data;
  },
  gcTime: 0,
  staleTime: 0,
  refetchOnWindowFocus: true,
});

/** Site admins only (#759): rebuild the stored published report from today's data. */
export async function regenerateResultsReport(slug: string, csrfToken: string) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/results/regeneration', {
      params: {path: {slug}},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** Site admins only: withdraw an earlier version of the published report, for good. */
export async function withdrawResultsReportVersion(slug: string, versionId: number, csrfToken: string) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/results/versions/{versionId}/withdrawal', {
      params: {path: {slug, versionId}},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}
