import {queryOptions} from '@tanstack/react-query';

import type {components} from '../schema';
import {ApiContractError, api, requireApiData} from '../client';

export const adminParticipantRosterQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-participant-roster', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/participants', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

export async function putAdminParticipantAccess(
  conversationId: number,
  participantId: number,
  body: components['schemas']['AdminParticipantAccessRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT(
      '/admin/conversations/{conversationId}/participants/{participantId}/access',
      {
        params: {path: {conversationId, participantId}},
        body,
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

export const adminFlagQueueQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-flag-queue', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/flags', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 5_000,
});

export async function putAdminFlagResolution(
  conversationId: number,
  flagId: number,
  body: components['schemas']['AdminFlagResolutionRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT(
      '/admin/conversations/{conversationId}/flags/{flagId}/resolution',
      {
        params: {path: {conversationId, flagId}},
        body,
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

export const adminInvitationRosterQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-invitation-roster', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/invitations', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

export async function putAdminInvitations(
  conversationId: number,
  body: components['schemas']['AdminInvitationBatchRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.PUT('/admin/conversations/{conversationId}/invitations', {
      params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function deleteAdminInvitation(
  conversationId: number,
  inviteId: number,
  csrfToken: string,
) {
  return (
    await requireApiData(api.DELETE(
      '/admin/conversations/{conversationId}/invitations/{inviteId}',
      {
        params: {path: {conversationId, inviteId}},
        headers: {'X-CSRFToken': csrfToken},
      },
    ))
  ).data;
}

/** The batches of access codes with their counts (#544). Counts only: no answer of this
 *  query holds a code, so it is safe in the query cache. */
export const adminAccessCodeBatchesQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-access-code-batches', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/access-code-batches', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

/** Make a batch of codes. The answer is the only one that ever holds them, so this is
 *  called directly, never through a React Query mutation or query: both caches would
 *  keep the answer after the page is left. */
export async function postAdminAccessCodeBatch(
  conversationId: number,
  body: components['schemas']['AdminAccessCodeBatchRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/admin/conversations/{conversationId}/access-code-batches', {
      params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

/** Import the organizers' own codes. Called directly, never through a React Query
 *  mutation: the mutation cache keeps a mutation's variables, and these hold codes. */
export async function postAdminAccessCodeImport(
  conversationId: number,
  body: components['schemas']['AdminAccessCodeImportRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/admin/conversations/{conversationId}/access-code-imports', {
      params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function postAdminAccessCodeBatchWithdrawal(
  conversationId: number, batchId: number, csrfToken: string,
) {
  return (
    await requireApiData(api.POST(
      '/admin/conversations/{conversationId}/access-code-batches/{batchId}/withdrawal',
      {params: {path: {conversationId, batchId}}, headers: {'X-CSRFToken': csrfToken}},
    ))
  ).data;
}

/** Withdraw one code by typing it. Called directly, never through a React Query
 *  mutation: the mutation cache keeps a mutation's variables, and this one is a code. */
export async function postAdminAccessCodeWithdrawal(
  conversationId: number,
  body: components['schemas']['AdminAccessCodeWithdrawalRequest'],
  csrfToken: string,
) {
  return (
    await requireApiData(api.POST('/admin/conversations/{conversationId}/access-code-withdrawals', {
      params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
    }))
  ).data;
}

export async function postAdminParticipantAccessWithdrawal(
  conversationId: number, participantId: number, csrfToken: string,
) {
  return (
    await requireApiData(api.POST(
      '/admin/conversations/{conversationId}/participants/{participantId}/access-withdrawal',
      {params: {path: {conversationId, participantId}}, headers: {'X-CSRFToken': csrfToken}},
    ))
  ).data;
}

export const adminRoleRosterQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-role-roster', conversationId],
  queryFn: async () => (await requireApiData(api.GET('/admin/conversations/{conversationId}/roles', {params: {path: {conversationId}}}))).data,
  staleTime: 10_000,
});

export async function putAdminRoles(
  conversationId: number, participantId: number,
  body: components['schemas']['AdminRoleSetRequest'], csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/roles/{participantId}', {
    params: {path: {conversationId, participantId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const siteTasksQuery = () => queryOptions({
  queryKey: ['site-tasks'],
  queryFn: async () => (await requireApiData(api.GET('/admin/tasks'))).data,
  staleTime: 0,
});

/** Admin home (#538): the consultations the viewer holds a role in. Always refetched on
 *  arrival (`staleTime: 0`): a role, status, delete or moderation elsewhere in the console
 *  changes what it shows, and nothing invalidates it from there. */
export const adminHomeQuery = () => queryOptions({
  queryKey: ['admin-home'],
  queryFn: async () => (await requireApiData(api.GET('/admin/home'))).data,
  staleTime: 0,
});

export const adminCatalogQuery = () => queryOptions({
  queryKey: ['admin-catalog'],
  queryFn: async () => (await requireApiData(api.GET('/admin'))).data,
  staleTime: 5_000,
});

export async function postAdminConversation(
  body: components['schemas']['AdminConversationCreateRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations', {
    body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function postGlobalAdminGrant(
  body: components['schemas']['GlobalAdminGrantRequest'], csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/global-admin-grants', {
    body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putGlobalAdmin(
  participantId: number,
  body: components['schemas']['GlobalAdminSetRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/global-admins/{participantId}', {
    params: {path: {participantId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const reminderTestQuery = () => queryOptions({
  queryKey: ['admin-reminder-test'],
  queryFn: async () => (await requireApiData(api.GET('/admin/reminder-test'))).data,
  staleTime: 30_000,
});

export async function postReminderTestSend(
  body: components['schemas']['ReminderTestSendRequest'], csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/reminder-test-sends', {
    body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const staffReminderQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-staff-reminder', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/reminder-dry-run', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

export async function postStaffReminderDryRun(
  conversationId: number,
  body: components['schemas']['StaffReminderDryRunRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/reminder-dry-runs', {
    params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function postStaffReminderSend(
  conversationId: number,
  body: components['schemas']['StaffReminderSendRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/reminder-staff-sends', {
    params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const participantRemindersQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-participant-reminders', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/participant-reminders', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

export async function postParticipantReminder(
  conversationId: number,
  body: components['schemas']['ParticipantReminderQueueRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/participant-reminders', {
    params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function postParticipantReminderRun(conversationId: number, reminderId: number, csrfToken: string) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/participant-reminders/{reminderId}/runs', {
    params: {path: {conversationId, reminderId}}, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const updatesDownloadQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-updates-download', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/updates-download', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 10_000,
});

/** One file of who agreed to updates (#323). A POST with the CSRF token, so the file is
 *  read into memory here. The caller hands it to the browser at once and must not put it
 *  in query or mutation state, where it would stay. The name comes from the server: it
 *  carries the consultation and the UTC time the file was made. */
export async function postUpdatesDownload(
  conversationId: number,
  file: components['schemas']['UpdatesDownloadRequest']['file'],
  csrfToken: string,
): Promise<{blob: Blob; filename: string}> {
  const result = await api.POST('/admin/conversations/{conversationId}/updates-downloads', {
    params: {path: {conversationId}}, body: {file}, headers: {'X-CSRFToken': csrfToken},
    parseAs: 'blob',
  });
  const blob = await requireApiData<Blob>(Promise.resolve(result));
  const named = /filename="([^"]+)"/.exec(result.response.headers.get('Content-Disposition') ?? '');
  return {blob, filename: named?.[1] ?? (file === 'csv' ? 'updates-agreed.csv' : 'updates-talk-pages.txt')};
}

export type AuditFilters = {
  category?: components['schemas']['AuditCategory'];
  actor?: number;
  page: number;
};

export const adminAuditQuery = (conversationId: number, query: AuditFilters) => queryOptions({
  queryKey: ['admin-audit', conversationId, query],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/audit', {
      params: {path: {conversationId}, query},
    }))
  ).data,
  gcTime: 0,
});

export const adminActivityQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-lifecycle', conversationId, 'activity'],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}/activity', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 5_000,
  retry: false,
});

export const adminLifecycleQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-lifecycle', conversationId],
  queryFn: async () => (
    await requireApiData(api.GET('/admin/conversations/{conversationId}', {
      params: {path: {conversationId}},
    }))
  ).data,
  staleTime: 5_000,
});

export async function putAdminPhase(
  conversationId: number,
  body: components['schemas']['AdminPhaseAdvanceRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/phase', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putAdminPhases(
  conversationId: number,
  body: components['schemas']['AdminAdvancedPhasesRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/phases', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function createAdminPhase6Initialization(
  conversationId: number, csrfToken: string,
) {
  return (await requireApiData(api.POST(
    '/admin/conversations/{conversationId}/phase6-initialization',
    {
      params: {path: {conversationId}},
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function putAdminPause(
  conversationId: number,
  body: components['schemas']['AdminPauseRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/pause', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putAdminArchive(
  conversationId: number,
  body: components['schemas']['AdminArchiveRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/archive', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putAdminSchedule(
  conversationId: number,
  body: components['schemas']['AdminScheduleRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/schedule', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function createAdminPublication(
  conversationId: number,
  body: components['schemas']['AdminPublicationRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/publication', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function exportConfiguration(conversationId: number) {
  return (await requireApiData(api.GET(
    '/admin/conversations/{conversationId}/configuration',
    {params: {path: {conversationId}}},
  ))).data;
}

/** End participation early (#770): the shorter route to the Report window, nothing published. */
export async function createAdminParticipationEnd(
  conversationId: number,
  body: components['schemas']['AdminParticipationEndRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST('/admin/conversations/{conversationId}/participation-end', {
    params: {path: {conversationId}}, body,
    headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export const adminSettingsQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-settings', conversationId],
  queryFn: async () => (await requireApiData(api.GET(
    '/admin/conversations/{conversationId}/settings',
    {params: {path: {conversationId}}},
  ))).data,
  staleTime: 10_000,
});

export async function putAdminSettings(
  conversationId: number,
  body: components['schemas']['AdminSettingsRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/settings',
    {params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

export async function putAdminRecommendationTier(
  conversationId: number,
  body: components['schemas']['AdminRecommendationTierRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/recommendation-tier',
    {params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

/** Close or reopen new participant statements by hand (#304 part a). */
export async function putAdminNewStatements(
  conversationId: number,
  body: components['schemas']['AdminNewStatementsRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/new-statements',
    {params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

/** Switch a feature on trial on or off for this consultation (Settings > Beta). */
export async function putAdminBetaFeature(
  conversationId: number,
  feature: components['schemas']['BetaFeatureKey'],
  body: components['schemas']['AdminBetaFeatureRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/beta-features/{feature}',
    {params: {path: {conversationId, feature}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

/** A reason from the organizers, in the Arguments beta (#400). */
export async function createAdminReason(
  conversationId: number,
  featuredId: number,
  body: components['schemas']['CreateArgumentRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST(
    '/admin/conversations/{conversationId}/featured-selections/{featuredId}/reasons',
    {params: {path: {conversationId, featuredId}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

/** Which channels this consultation's reminders may use (owner Q161, Q162). */
export async function putAdminReminderChannels(
  conversationId: number,
  body: components['schemas']['AdminReminderChannelsRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/reminder-channels',
    {params: {path: {conversationId}}, body, headers: {'X-CSRFToken': csrfToken}},
  ))).data;
}

/** The organizers' and site admins' preview of the results report, or, once the report is published, the
 *  published report's path to go to instead. */
export type AdminReportPreview =
  | {state: 'preview'; report: components['schemas']['ResultsReport']}
  | {state: 'published'; reportPath: string};

/** Every open of the page fetches once: nothing is kept after it closes (`gcTime: 0`), so
 *  the numbers are live and each open writes one audit event. Focus and reconnect do not
 *  refetch, so leaving the tab and coming back adds no rows. Read it with `useQuery`, not
 *  `useSuspenseQuery`: suspense raises gcTime to at least a second, so a quick reopen
 *  would be served from the cache. */
export const adminReportPreviewQuery = (conversationId: number, route?: string, mode?: 'final', view?: 'participant') => queryOptions({
  queryKey: ['admin-report-preview', conversationId, route ?? null, mode ?? null, view ?? null],
  queryFn: async (): Promise<AdminReportPreview> => {
    try {
      const query = {...(route ? {route} : {}), ...(mode ? {mode} : {}), ...(view ? {view} : {})};
      const {data} = await requireApiData(api.GET(
        '/admin/conversations/{conversationId}/report-preview',
        {params: route || mode || view ? {path: {conversationId}, query} : {path: {conversationId}}},
      ));
      return {state: 'preview', report: data};
    } catch (error) {
      const report = error instanceof ApiContractError && error.code === 'conversation_closed'
        ? (error.details as {report?: unknown} | undefined)?.report : undefined;
      if (typeof report === 'string') return {state: 'published', reportPath: report};
      throw error;
    }
  },
  gcTime: 0,
  refetchOnWindowFocus: false,
  refetchOnReconnect: false,
});

export const adminTerminationQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-termination', conversationId],
  queryFn: async () => (await requireApiData(api.GET(
    '/admin/conversations/{conversationId}/termination',
    {params: {path: {conversationId}}},
  ))).data,
  staleTime: 0,
});

export async function deleteAdminConversation(
  conversationId: number,
  csrfToken: string,
) {
  return (await requireApiData(api.DELETE(
    '/admin/conversations/{conversationId}',
    {
      params: {path: {conversationId}},
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export const adminStatementWorkspaceQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-statement-workspace', conversationId],
  queryFn: async () => (await requireApiData(api.GET(
    '/admin/conversations/{conversationId}/statements',
    {params: {path: {conversationId}}},
  ))).data,
  staleTime: 5_000,
});

export async function putAdminStatementModerationPolicy(
  conversationId: number,
  body: components['schemas']['AdminStatementModerationPolicyRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/statement-moderation-policy',
    {
      params: {path: {conversationId}}, body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function putAdminStatementModeration(
  conversationId: number,
  statementId: number,
  body: components['schemas']['AdminStatementModerationRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/statements/{statementId}/moderation',
    {
      params: {path: {conversationId, statementId}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function putAdminStatementMeta(
  conversationId: number,
  statementId: number,
  body: components['schemas']['AdminStatementMetaRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/statements/{statementId}/meta',
    {
      params: {path: {conversationId, statementId}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function postAdminStatementImport(
  conversationId: number,
  body: components['schemas']['AdminStatementImportRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST(
    '/admin/conversations/{conversationId}/statement-imports',
    {
      params: {path: {conversationId}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function postAdminSeedStatement(
  conversationId: number,
  body: components['schemas']['AdminSeedStatementRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.POST(
    '/admin/conversations/{conversationId}/statements',
    {
      params: {path: {conversationId}},
      body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export const adminFeaturedWorkspaceQuery = (conversationId: number) => queryOptions({
  queryKey: ['admin-featured-workspace', conversationId],
  queryFn: async () => (await requireApiData(api.GET(
    '/admin/conversations/{conversationId}/featured-statements',
    {params: {path: {conversationId}}},
  ))).data,
  staleTime: 5_000,
});

export async function putAdminFeaturedStatement(
  conversationId: number,
  statementId: number,
  body: components['schemas']['AdminFeaturedSelectionRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/featured-statements/{statementId}',
    {
      params: {path: {conversationId, statementId}}, body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function deleteAdminFeaturedSelection(
  conversationId: number, featuredId: number, csrfToken: string,
) {
  return (await requireApiData(api.DELETE(
    '/admin/conversations/{conversationId}/featured-selections/{featuredId}',
    {
      params: {path: {conversationId, featuredId}},
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

/** Correct spelling or grammar in an approved statement (#757). */
export async function putAdminStatementText(
  conversationId: number,
  statementId: number,
  body: components['schemas']['AdminFeaturedTextRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/statements/{statementId}/text',
    {
      params: {path: {conversationId, statementId}}, body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function putAdminFeaturedText(
  conversationId: number,
  featuredId: number,
  body: components['schemas']['AdminFeaturedTextRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/featured-selections/{featuredId}/text',
    {
      params: {path: {conversationId, featuredId}}, body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function putAdminFeaturedArgument(
  conversationId: number,
  argumentId: number,
  body: components['schemas']['AdminFeaturedArgumentRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT(
    '/admin/conversations/{conversationId}/featured-arguments/{argumentId}',
    {
      params: {path: {conversationId, argumentId}}, body,
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

export async function deleteAdminFeaturedArgument(
  conversationId: number, argumentId: number, csrfToken: string,
) {
  return (await requireApiData(api.DELETE(
    '/admin/conversations/{conversationId}/featured-arguments/{argumentId}',
    {
      params: {path: {conversationId, argumentId}},
      headers: {'X-CSRFToken': csrfToken},
    },
  ))).data;
}

/** canivote's eligibility policies an organizer may choose from (#530). The server caches
 *  canivote's answer for ten minutes, so a list that loaded is kept as long; "cannot be
 *  loaded" is not kept, so the next page that needs the list asks again. */
export const adminEligibilityPoliciesQuery = () => queryOptions({
  queryKey: ['admin-eligibility-policies'],
  queryFn: async () => (await requireApiData(api.GET('/admin/eligibility-policies'))).data,
  staleTime: (query) => (query.state.data?.available ? 600_000 : 0),
});

export async function postAdminLabel(body: components['schemas']['AdminLabelCreate'], csrfToken: string) {
  return (await requireApiData(api.POST('/admin/labels', {
    body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putAdminLabel(
  labelId: number, body: components['schemas']['AdminLabelUpdate'], csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/labels/{labelId}', {
    params: {path: {labelId}}, body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function deleteAdminLabel(labelId: number, csrfToken: string) {
  return (await requireApiData(api.DELETE('/admin/labels/{labelId}', {
    params: {path: {labelId}}, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putConversationLabels(conversationId: number, labelIds: number[], expectedLabelIds: number[], csrfToken: string) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/labels', {
    params: {path: {conversationId}}, body: {labelIds, expectedLabelIds}, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function putDashboardListing(
  conversationId: number, listing: components['schemas']['DashboardListing'], csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/conversations/{conversationId}/listing', {
    params: {path: {conversationId}}, body: {listing}, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}

export async function reviewConsultationRequest(
  requestId: number, body: components['schemas']['OrganizerRequestReview'], csrfToken: string,
) {
  return (await requireApiData(api.PUT('/admin/consultation-requests/{requestId}', {
    params: {path: {requestId}}, body, headers: {'X-CSRFToken': csrfToken},
  }))).data;
}
