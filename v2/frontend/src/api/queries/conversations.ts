import {queryOptions} from '@tanstack/react-query';

import type {components} from '../schema';
import {api, requireApiData} from '../client';

export type ConversationSpace = 'real' | 'demo';

export const conversationLaneQuery = (space: ConversationSpace) => queryOptions({
  queryKey: ['conversation-lane', space],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations', {
      params: {query: {space}},
    }))
  ).data,
  staleTime: 15_000,
});

export const conversationAboutQuery = (slug: string) => queryOptions({
  queryKey: ['conversation-about', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/about', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 15_000,
});

export const conversationWorkspaceQuery = (slug: string) => queryOptions({
  queryKey: ['conversation-workspace', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/workspace', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

export const moderationLogQuery = (slug: string) => queryOptions({
  queryKey: ['moderation-log', slug],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/conversations/{slug}/moderation-log', {
      signal, cache: 'no-store', params: {path: {slug}},
    }))
  ).data,
  gcTime: 0,
  staleTime: 0,
});

export const conversationOutputQuery = (
  slug: string,
  outputKey: components['schemas']['ConversationOutputDetail']['key'],
) => queryOptions({
  queryKey: ['conversation-output', slug, outputKey],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/conversations/{slug}/outputs/{outputKey}', {
      signal, cache: 'no-store', params: {path: {slug, outputKey}},
    }))
  ).data,
  gcTime: 0,
  staleTime: 0,
});

export async function submitConsultationRequest(
  body: components['schemas']['OrganizerRequestSubmission'], csrfToken: string,
) {
  return (await requireApiData(api.POST('/consultation-requests', {
    body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

/** One signed-in person's private counts. Fetch only when the view is opened. */
export const ownContributionsQuery = () => queryOptions({
  queryKey: ['own-contributions'],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/contributions', {signal, cache: 'no-store'}))
  ).data,
  gcTime: 0,
  retry: false,
  refetchOnWindowFocus: true,
  refetchOnMount: 'always',
});

const recognitionPath = '/contributions/{slug}/recognition';

export const recognitionQuery = (slug: string) => queryOptions({
  queryKey: ['recognition', slug],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET(recognitionPath, {params: {path: {slug}}, signal, cache: 'no-store'}))
  ).data.items,
  gcTime: 0,
  retry: false,
  refetchOnWindowFocus: true,
  refetchOnMount: 'always',
});

export async function changeRecognition(slug: string, csrfToken: string, body: components['schemas']['RecognitionChoice']) {
  return requireApiData(api.PUT(recognitionPath, {params: {path: {slug}}, body, headers: {'X-CSRFToken': csrfToken}}));
}

export const sharedRecognitionQuery = (token: string) => queryOptions({
  queryKey: ['shared-recognition', token],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/recognition', {
      params: {header: {'X-Recognition-Link': token}}, signal, cache: 'no-store',
    }))
  ).data,
  gcTime: 0,
  retry: false,
  refetchOnWindowFocus: true,
  refetchOnMount: 'always',
});
