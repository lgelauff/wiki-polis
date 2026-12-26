import {MutationCache, QueryCache, QueryClient} from '@tanstack/react-query';

import {ApiContractError, requiresLogout} from './api/client';
import {isMaintenance, MAINTENANCE_RECHECK_MS} from './maintenance';

/** The server logs a single-consultation (voucher) account out where it finds that the
 *  account's code was withdrawn (#514). Any request that reports it makes the shell ask
 *  for the session again, which then carries the one-time logout note. */
function endsTheSession(error: unknown): boolean {
  if (!(error instanceof Error) || !('code' in error) || error.code !== 'access_required') return false;
  const details = (error as {details?: unknown}).details as {reason?: unknown} | undefined;
  return details?.reason === 'access-voucher-revoked';
}

/** An action refused because the person joined and has since lost access (#405 part c). */
function losesAccess(error: unknown): boolean {
  if (!(error instanceof ApiContractError) || error.code !== 'access_required') return false;
  const details = error.details as {viewer?: unknown} | undefined;
  return details?.viewer === 'access_lost';
}

export function createQueryClient(): QueryClient {
  const onError = (error: unknown) => {
    // A maintenance refusal (#619) also re-reads the session, so its `maintenance` flag (and a
    // site admin's banner) catches up without waiting for the session to go stale.
    if (endsTheSession(error) || isMaintenance(error) || requiresLogout(error)) {
      void client.invalidateQueries({queryKey: ['session']});
    }
    // A write refused for the missing consent tick (#518): re-read the workspace, so a tab
    // whose cached copy no longer asks for the tick (a sign-in elsewhere, say) shows it again.
    if (error instanceof ApiContractError && error.code === 'consent_required') {
      void client.invalidateQueries({queryKey: ['conversation-workspace']});
    }
  };
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({onError}),
    mutationCache: new MutationCache({onError: (error) => {
      onError(error);
      // An action refused for lost access mid-session: re-read the workspace, so the
      // access-lost notice appears without a reload. Mutations only: the workspace read
      // itself still loads for such a person, and a read refused this way must not loop.
      if (losesAccess(error)) void client.invalidateQueries({queryKey: ['conversation-workspace']});
    }}),
    defaultOptions: {
      // A server-side account change can surface on a read or a write. Let
      // the shared logout choice replace the page in either case (#514).
      mutations: {throwOnError: requiresLogout},
      queries: {
        throwOnError: requiresLogout,
        retry: (failureCount, error) => {
          if (requiresLogout(error)) return false;
          if ('code' in error && typeof error.code === 'string') {
            return !['unauthorized', 'forbidden', 'invite_only', 'access_required', 'not_found',
              'maintenance', 'pseudonyms_unavailable'].includes(error.code)
              && failureCount < 2;
          }
          return failureCount < 2;
        },
        refetchOnWindowFocus: false,
        // A screen refused for maintenance (#619) is not retried, but asks again every half
        // minute, so it comes back by itself once the switch is off.
        refetchInterval: (query) => isMaintenance(query.state.error) ? MAINTENANCE_RECHECK_MS : false,
      },
    },
  });
  return client;
}
