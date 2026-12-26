import {useCallback, useState} from 'react';
import {useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import {adminFeaturedWorkspaceQuery, adminLifecycleQuery, adminSettingsQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {displayStatementNumber} from '../../statement-number';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {ArgumentLine} from './admin-argument-line';
import {contentTabs} from './admin-content-tabs';
import {AdminShell} from './admin-shell';
import {AdminTabStrip} from './admin-tab-strip';

/** Use the same scoped argument list and commands as Moderation › Featured. */
export function AdminArgumentsPage({conversationId, csrfToken}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const client = useQueryClient();
  const query = adminFeaturedWorkspaceQuery(conversationId);
  const {data} = useSuspenseQuery(query);
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const [filter, setFilter] = useState('all');
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismiss = useCallback(() => setToast(null), []);
  const rows = data.selected.flatMap((parent) => parent.arguments.map((argument) => ({parent, argument})))
    .filter(({parent, argument}) => filter === 'all' || (argument.hidden || parent.hidden) === (filter === 'hidden'))
    .sort((a, b) => b.argument.id - a.argument.id);
  return <AdminShell title={msg('adminconv-doc-title', lifecycle.conversation.title)}
    data={lifecycle} gatingType={settings.conversation.gatingType}
    section="content" subPage={msg('featured-arguments-label')}
    toast={<LegacyToast toast={toast} onDismiss={dismiss} />}>
    <div className="admin-page">
      <h1>{msg('admin-shell-content')}</h1>
      <AdminTabStrip label={msg('admin-content-tabs-aria')} tabs={contentTabs(conversationId, msg)} current="arguments" />
      {data.selected.some((parent) => parent.arguments.length > 0) ? <>
        <div className="admin-toolbar">
          <label className="admin-sort">{msg('admin-arguments-filter')}
            <select value={filter} onChange={(event) => setFilter(event.target.value)}>
              <option value="all">{msg('admin-arguments-all')}</option>
              <option value="visible">{msg('admin-arguments-visible')}</option>
              <option value="hidden">{msg('admin-arguments-hidden')}</option>
            </select>
          </label>
        </div>
        {rows.length ? <ul className="admin-rows">
          {rows.map(({parent, argument}) => <li key={argument.id} className="admin-row">
            <div className="admin-row__context">
              #{displayStatementNumber(parent.statementId)} <bdi>{parent.text}</bdi>
              {parent.hidden && <> · {msg('admin-arguments-parent-hidden')}</>}
            </div>
            <div className="admin-row__sub">
              <span className="admin-row__id">#{argument.id}</span>{' '}
              <ArgumentLine argument={argument} conversationId={conversationId} csrfToken={csrfToken}
                refresh={() => void client.invalidateQueries({queryKey: query.queryKey})}
                showError={(message) => setToast({id: Date.now(), category: 'error', message})} />
            </div>
          </li>)}
        </ul> : <p className="admin-empty" role="status">{msg('admin-arguments-empty')}</p>}
      </> : <p className="admin-empty">{msg('featured-no-args')}</p>}
    </div>
  </AdminShell>;
}
