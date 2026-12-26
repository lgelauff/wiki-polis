import {useMutation, useQuery, useQueryClient} from '@tanstack/react-query';

import {featurePreferencesQuery, putFeaturePreference} from '../../api/queries';
import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';

type Feature = components['schemas']['FeaturePreferenceRequest']['feature'];

/** Use the account's stored setting or the server default (#677). Waiting on a preference
 *  never blocks the frame itself. Only change the display once the server confirms the save. */
export function useFeaturePreference(feature: Feature, csrfToken: string, available = true) {
  const client = useQueryClient();
  const options = featurePreferencesQuery();
  const read = useQuery({...options, enabled: available});
  const preference = available ? read.data?.[feature] : undefined;
  const enabled = preference?.choice ?? preference?.default;
  const save = useMutation({
    mutationFn: (next: boolean) => putFeaturePreference({feature, enabled: next}, csrfToken),
    onSuccess: async (data) => {
      await client.cancelQueries({queryKey: options.queryKey});
      client.setQueryData(options.queryKey, data);
    },
  });
  return {
    enabled,
    saving: save.isPending,
    saveFailed: save.isError,
    readFailed: available && read.isError,
    retry: () => { void read.refetch(); },
    toggle: () => { if (!save.isPending && enabled !== undefined) save.mutate(!enabled); },
  };
}

/** Put this switch at the end of the frame header. The name stays fixed for assistive
 *  technology, which announces the state via aria-checked. */
export function FeatureToggle({name, preference, disabled = false}: {
  disabled?: boolean;
  name: string;
  preference: ReturnType<typeof useFeaturePreference>;
}) {
  const msg = useMessage();
  const {enabled, saving, toggle, readFailed, retry} = preference;
  if (enabled === undefined) {
    return readFailed
      ? <button type="button" className="btn-small btn-muted" onClick={retry}>{msg('conv-feature-retry', name)}</button>
      : null;
  }
  return (
    <button type="button" className="feature-toggle" role="switch" aria-label={name}
      aria-checked={enabled} aria-disabled={saving || disabled} onClick={disabled ? undefined : toggle}>
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M2 12Q12 -2 22 12Q12 26 2 12Z" />
        <circle cx="12" cy="12" r="3" />
        {!enabled && <path d="M3 3L21 21" />}
      </svg>
      <span className="feature-toggle-label" aria-hidden="true">
        {enabled ? msg('conv-feature-on', name) : msg('conv-feature-off', name)}
      </span>
    </button>
  );
}
