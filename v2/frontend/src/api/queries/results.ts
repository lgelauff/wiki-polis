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

export const resultsReportQuery = (slug: string, anonymous = false) => queryOptions({
  queryKey: anonymous ? ['results-report', slug, 'anonymous'] : ['results-report', slug],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/conversations/{slug}/results', {
      params: {path: {slug}, query: anonymous ? {anon: 1} : {}}, signal, cache: 'no-store',
    }))
  ).data,
  // A personal HTML report belongs only to its current reader.
  gcTime: anonymous ? 30_000 : 0,
  staleTime: anonymous ? 30_000 : 0,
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

/** One dated version of a published report, without personal overlays (#766). */
export const resultsReportVersionQuery = (slug: string, versionId: number, anonymous = false) => queryOptions({
  queryKey: ['results-report-version', slug, versionId, anonymous],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/results/versions/{versionId}', {
      params: {path: {slug, versionId}, query: anonymous ? {anon: 1} : {}},
    }))
  ).data,
  staleTime: 60_000,
});
