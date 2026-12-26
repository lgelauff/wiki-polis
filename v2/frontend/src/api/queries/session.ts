import {queryOptions} from '@tanstack/react-query';

import {MAINTENANCE_RECHECK_MS} from '../../maintenance';
import {api, requireApiData} from '../client';
import type {components} from '../schema';

export const sessionQuery = () => queryOptions({
  queryKey: ['session'],
  queryFn: async () => (await requireApiData(api.GET('/session'))).data,
  staleTime: 30_000,
  // While maintenance mode is on (#619), look again every half minute, so a site admin's
  // banner goes away by itself when the switch is turned off.
  refetchInterval: (query) => query.state.data?.maintenance ? MAINTENANCE_RECHECK_MS : false,
});

/** One account's optional features. Discard these as soon as the last frame closes. */
export const featurePreferencesQuery = () => queryOptions({
  queryKey: ['feature-preferences'],
  queryFn: async ({signal}) => (
    await requireApiData(api.GET('/feature-preferences', {signal}))
  ).data,
  gcTime: 0,
});

export async function putFeaturePreference(
  body: components['schemas']['FeaturePreferenceRequest'],
  csrfToken: string,
) {
  return (await requireApiData(api.PUT('/feature-preferences', {
    headers: {'X-CSRFToken': csrfToken},
    body,
  }))).data;
}
