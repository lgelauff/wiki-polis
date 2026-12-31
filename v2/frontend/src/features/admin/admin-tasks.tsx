import {useQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {siteTasksQuery} from '../../api/queries';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';
import {useMessage} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {AdminTime} from './admin-time';

type Catalog = components['schemas']['AdminCatalog'];
type Row = Pick<Catalog['conversations'][number], 'id' | 'title' | 'status'> &
  components['schemas']['AdminTasks'] & {hidden?: boolean};

function TaskRow({row}: {row: Row}) {
  const msg = useMessage();
  const base = `/admin/conversations/${row.id}`;
  return <li className="admin-tasks__group">
    <strong><bdi>{row.title}</bdi></strong>
    <ul>
      {row.openFlags > 0 && <li><InternalLink href={`${base}/moderation/flags`}>
        {msg('admin-tasks-flags', row.openFlags)}
      </InternalLink></li>}
      {row.pendingStatements !== null && row.pendingStatements > 0 && <li><InternalLink href={`${base}/moderation/queue`}>
        {msg('admin-tasks-statements', row.pendingStatements)}
      </InternalLink></li>}
      {row.nextAction === 'featured' && <li><InternalLink href={`${base}/moderation/featured`}>
        {msg('admin-tasks-featured')}
      </InternalLink></li>}
      {row.nextAction === 'report' && <li><InternalLink href={`${base}/report-preview?mode=final`}>
        {msg('admin-tasks-report')}
      </InternalLink></li>}
      {row.nextAction === 'readiness' && <li><InternalLink href={`${base}#phaseControl`}>
        {msg('admin-tasks-readiness')}
      </InternalLink></li>}
      {row.scheduledAt && <li><InternalLink href={`${base}#phaseControl`}>
        {withNodes(msg('admin-tasks-scheduled', nodeSlot(0)), <AdminTime value={row.scheduledAt} moment />)}
      </InternalLink></li>}
    </ul>
  </li>;
}

/** Counts are live. No reminder is sent, and a scheduled date is never a
 *  claim that the move was completed or that human checks have been met. */
export function AdminTasks({rows, requests = 0, loading, failed}: {
  rows: Row[];
  requests?: number;
  loading?: boolean;
  failed?: boolean;
}) {
  const msg = useMessage();
  const active = rows.filter((row) =>
    row.openFlags || row.pendingStatements || row.scheduledAt || row.nextAction);
  const hidden = active.filter((row) => row.hidden);
  const incomplete = rows.some((row) => row.pendingStatements === null
    && (row.status === 'active' || row.status === 'paused'));
  if (!active.length && !requests && !incomplete && !loading && !failed) return null;
  return <section className="admin-tasks" aria-labelledby="admin-tasks-heading">
    <h2 id="admin-tasks-heading">{msg('admin-tasks-heading')}</h2>
    {requests > 0 && <p><a href="#organizer-requests" onClick={() => {
      const queue = document.getElementById('organizer-requests');
      const panel = queue?.closest('details');
      if (panel) panel.open = true;
      queue?.focus();
    }}>{msg('admin-tasks-requests', requests)}</a></p>}
    {loading && <p role="status">{msg('common-loading')}</p>}
    {failed && <p role="alert">{msg('admin-tasks-failed')}</p>}
    {incomplete && <p className="admin-note">{msg('admin-tasks-incomplete')}</p>}
    {active.length > hidden.length && <ul>
      {active.filter((row) => !row.hidden).map((row) => <TaskRow key={row.id} row={row} />)}
    </ul>}
    {hidden.length > 0 && <details>
      <summary>{msg('admin-tasks-hidden', hidden.length)}</summary>
      <ul>{hidden.map((row) => <TaskRow key={row.id} row={row} />)}</ul>
    </details>}
  </section>;
}

/** Keep the site-wide Polis lookup out of the catalog, also used by the
 *  consultation switcher and site-admin mutations. */
export function SiteTasks({catalog}: {catalog: Catalog}) {
  const {data, isPending, isError} = useQuery(siteTasksQuery());
  const rows = catalog.conversations.flatMap(({id, title, status, dashboard}) => {
    const tasks = !isError && data?.[id];
    return tasks ? [{id, title, status, hidden: dashboard.listing === 'hidden', ...tasks}] : [];
  });
  return <AdminTasks rows={rows} loading={isPending} failed={isError}
    requests={catalog.organizerRequests?.filter((row) => row.status === 'pending').length ?? 0} />;
}
