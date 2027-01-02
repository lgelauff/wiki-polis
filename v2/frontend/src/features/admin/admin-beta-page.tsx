import {useId, useState, type FormEvent} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {
  adminFeaturedWorkspaceQuery, adminLifecycleQuery, adminSettingsQuery, putAdminBetaFeature,
} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {AdminSettingsFrame, SettingValue} from './admin-settings-page';

type Feature = components['schemas']['AdminBetaFeature'];

/** What the page says about each feature on trial. Exhaustive on purpose: a new key in the
 *  schema fails the typecheck here until it has its texts. */
const FEATURE_TEXTS = {
  arguments: (msg) => ({
    name: msg('admin-beta-arguments-name'),
    description: msg('admin-beta-arguments-description'),
    until: msg('admin-beta-arguments-until'),
    locked: msg('admin-beta-arguments-locked'),
  }),
  explore_packs: (msg) => ({
    name: msg('admin-beta-packs-name'),
    description: msg('admin-beta-packs-description'),
    until: msg('admin-beta-packs-until'),
    locked: msg('admin-beta-packs-locked'),
  }),
} satisfies Record<Feature['key'], (msg: Message) => {
  name: string; description: string; until: string; locked: string;
}>;

function errorCopy(msg: Message, error: Error): string {
  if (error instanceof ApiContractError && error.code === 'organizer_reasons_present') {
    return msg('admin-beta-arguments-has-reasons');
  }
  return msg('adminconv-command-failed');
}

/** Settings > Beta: the features an organizer can try out in this consultation, each with
 *  what changes for participants and until when the answer can change. One Save. */
export function AdminBetaPage({conversationId, csrfToken}: {conversationId: number; csrfToken: string}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const ids = useId();
  const options = adminSettingsQuery(conversationId);
  const {data} = useSuspenseQuery(options);
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const [draft, setDraft] = useState<Partial<Record<Feature['key'], boolean>>>({});
  const features = data.betaFeatures ?? [];
  const canEdit = data.capabilities.edit;
  const save = useMutation({
    mutationFn: async () => {
      let changed = false;
      for (const {key, enabled, changeable} of features) {
        const wanted = draft[key];
        if (!changeable || wanted === undefined || wanted === enabled) continue;
        const receipt = await putAdminBetaFeature(conversationId, key, {enabled: wanted}, csrfToken);
        queryClient.setQueryData(options.queryKey, receipt.settings);
        changed = changed || receipt.changed;
      }
      return changed;
    },
    onSuccess: () => {
      setDraft({});
      // Content > Arguments offers the organizers' reasons by this answer.
      void queryClient.invalidateQueries({queryKey: adminFeaturedWorkspaceQuery(conversationId).queryKey});
    },
    // A phase can have started since the page was opened: show what the server says now.
    onError: () => queryClient.invalidateQueries({queryKey: options.queryKey}),
  });
  const locked = save.error instanceof ApiContractError && save.error.code === 'beta_feature_locked';
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    save.mutate();
  }
  return <AdminSettingsFrame conversationId={conversationId} gatingType={data.conversation.gatingType}
    lifecycle={lifecycle} tab="beta">
    <form className="settings-form" onSubmit={submit}>
      <p className="settings-hint">{msg('admin-beta-intro')}</p>
      {features.map(({key, enabled, changeable}) => {
        const text = FEATURE_TEXTS[key](msg);
        const id = `${ids}-${key}`;
        return <section key={key} aria-labelledby={id}>
          <h2 id={id}>{text.name}</h2>
          <p id={`${id}-description`}>{text.description}</p>
          {canEdit && changeable ? <label className="checkbox-label">
            <input type="checkbox" name={key} checked={draft[key] ?? enabled}
              aria-describedby={`${id} ${id}-description ${id}-until`}
              onChange={(event) => {
                const {checked} = event.target;
                setDraft((current) => ({...current, [key]: checked}));
                save.reset();
              }} />
            {msg('admin-beta-use')}
          </label> : <SettingValue label={msg('admin-beta-use')}
            value={enabled ? msg('admin-settings-value-yes') : msg('admin-settings-value-no')} />}
          <p className="settings-hint" id={`${id}-until`}>{changeable ? text.until : text.locked}</p>
        </section>;
      })}
      {canEdit && <footer>
        {features.some(({changeable}) => changeable) && <button type="submit" className="admin-button admin-button--primary"
          disabled={save.isPending}>{save.isPending ? msg('admin-saving') : msg('admin-save')}</button>}
        <div className="settings-status" role="status">
          {save.isSuccess && <p key={save.submittedAt}>{save.data ? msg('admin-settings-saved') : msg('admin-settings-unchanged')}</p>}
        </div>
        {/* Once the fresh answer is in, the feature itself says why it is locked. */}
        {save.error && !(locked && features.every(({changeable}) => !changeable)) && <p role="alert">{errorCopy(msg, save.error)}</p>}
      </footer>}
    </form>
  </AdminSettingsFrame>;
}
