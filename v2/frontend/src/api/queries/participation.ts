import {queryOptions} from '@tanstack/react-query';

import type {components} from '../schema';
import {api, requireApiData} from '../client';

export const identityRevealQuery = (slug: string) => queryOptions({
  queryKey: ['identity-reveal', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/identity-reveal', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

export async function createIdentityReveal(slug: string, csrfToken: string) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/identity-reveal', {
      params: {path: {slug}},
      body: {confirm: true},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** The signed-in person's own reminder choices, for every consultation they joined (#576 part b). */
export const reminderSettingsQuery = () => queryOptions({
  queryKey: ['reminder-settings'],
  queryFn: async () => (await requireApiData(api.GET('/reminder-settings'))).data,
  staleTime: 0,
});

export async function putReminderSettings(
  slug: string,
  body: components['schemas']['ReminderSettingsRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT('/reminder-settings/{slug}', {
      params: {path: {slug}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** "Check again" for the signed-in person's own paused wiki-mail (#580). It names nobody: the
 *  server checks the caller's own account. */
export async function checkReminderMail(csrfToken: string) {
  return (
    await requireApiData(api.POST('/reminder-mail-check', {
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export const participationEntryQuery = (slug: string) => queryOptions({
  queryKey: ['participation-entry', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/participation-entry', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

export async function getPseudonymSuggestions(slug: string) {
  return (
    await requireApiData(api.GET('/conversations/{slug}/pseudonym-suggestions', {
      params: {path: {slug}},
    }))
  ).data;
}

export const pseudonymSuggestionsQuery = (slug: string) => queryOptions({
  queryKey: ['pseudonym-suggestions', slug],
  queryFn: () => getPseudonymSuggestions(slug),
  staleTime: 0,
});

export async function createParticipation(
  slug: string,
  body: components['schemas']['CreateParticipationRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/participation', {
      params: {path: {slug}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** What the code page (/c/<slug>/v) shows before a code is entered. The key names the
 *  consultation only: an access code is never part of a query key. */
export const accessCodePageQuery = (slug: string) => queryOptions({
  queryKey: ['access-code-page', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/access-code', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

/** Enter an access code. The code goes in the request body only. Called directly, not
 *  through a mutation, so no cache holds the code. */
export async function enterAccessCode(
  slug: string,
  body: components['schemas']['AccessCodeEntryRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/access-code', {
      params: {path: {slug}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export const exploreStateQuery = (slug: string) => queryOptions({
  queryKey: ['explore-state', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/explore', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
  // A read after a response brings the next statement: only Next statement may do that, not
  // a connection that comes back.
  refetchOnReconnect: false,
});

/** Read only when reviewing. The ordinary queue never carries the participant's
 *  answers, and this separate list is dropped when its view unmounts. */
export const exploreAnswersQuery = (slug: string) => queryOptions({
  queryKey: ['explore-answers', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/explore', {
      params: {path: {slug}, query: {includeAnswers: true}},
    }))
  ).data.answers ?? [],
  gcTime: 0,
});

export async function putExploreVote(
  slug: string,
  statementId: number,
  body: components['schemas']['ExploreVoteRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT('/conversations/{slug}/statements/{statementId}/vote', {
      params: {path: {slug, statementId}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function createStatement(
  slug: string,
  body: components['schemas']['CreateStatementRequest'],
  csrfToken: string,
  idempotencyKey: string,
) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/statements', {
      params: {
        path: {slug},
        header: {'Idempotency-Key': idempotencyKey},
      },
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** One check on a draft at the Check step (#559 part a). Nothing is stored. */
export async function checkStatementDraft(
  slug: string,
  criterion: components['schemas']['ExploreState']['statementChecks'][number],
  text: string,
  derivedFromStatementId: number | null,
  csrfToken: string,
  signal?: AbortSignal,
) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/statement-checks/{criterion}', {
      params: {path: {slug, criterion}},
      body: derivedFromStatementId === null ? {text} : {text, derivedFromStatementId},
      headers: {'X-CSRFToken': csrfToken},
      ...(signal ? {signal} : {}),
    }))
  ).data;
}

export const argumentMappingQuery = (slug: string) => queryOptions({
  queryKey: ['argument-mapping', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/arguments', {
      params: {path: {slug}},
    }))
  ).data,
  staleTime: 0,
});

/** The open list of reasons in the Arguments beta (#400). */
export const reasonsQuery = (slug: string) => queryOptions({
  queryKey: ['reasons', slug],
  queryFn: async () => (
    await requireApiData(api.GET('/conversations/{slug}/reasons', {params: {path: {slug}}}))
  ).data,
  staleTime: 0,
});

export async function putReasonTick(slug: string, reasonId: number, selected: boolean, csrfToken: string) {
  return (
    await requireApiData(api.PUT('/conversations/{slug}/reasons/{reasonId}', {
      params: {path: {slug, reasonId}},
      body: {selected},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function putReasonsDone(slug: string, featuredStatementId: number, csrfToken: string) {
  return (
    await requireApiData(api.PUT('/conversations/{slug}/featured-statements/{featuredStatementId}/reasons-done', {
      params: {path: {slug, featuredStatementId}},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function createArgument(
  slug: string,
  featuredStatementId: number,
  body: components['schemas']['CreateArgumentRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST(
      '/conversations/{slug}/featured-statements/{featuredStatementId}/arguments',
      {
        params: {path: {slug, featuredStatementId}},
        body,
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

export async function skipArgumentContribution(
  slug: string,
  featuredStatementId: number,
  side: 'pro' | 'con',
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT(
      '/conversations/{slug}/featured-statements/{featuredStatementId}/contributions/{side}/skip',
      {
        params: {path: {slug, featuredStatementId, side}},
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

export async function putArgumentPriority(
  slug: string,
  argumentId: number,
  selected: boolean,
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT(
      '/conversations/{slug}/arguments/{argumentId}/priority',
      {
        params: {path: {slug, argumentId}},
        body: {selected},
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

export async function createContentFlag(
  slug: string,
  body: components['schemas']['CreateContentFlagRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/flags', {
      params: {path: {slug}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** Record the consent tick in a practice conversation, which has no join page (#518). */
export async function postPracticeConsent(slug: string, csrfToken: string) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/practice-consent', {
      params: {path: {slug}},
      body: {consent: true},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** Only invoked when the participant opens a completed pack. The first opening
 *  is recorded, so the request uses POST and the current CSRF token. */
export async function openExplorePack(slug: string, number: number, compare: boolean, csrfToken: string) {
  return (
    await requireApiData(api.POST('/conversations/{slug}/explore/packs', {
      params: {path: {slug}},
      body: {number, compare},
      headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}
