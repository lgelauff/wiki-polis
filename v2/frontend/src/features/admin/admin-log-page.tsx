import {useState, useTransition} from 'react';
import {useSuspenseQuery} from '@tanstack/react-query';

import {adminAuditQuery, adminLifecycleQuery, adminSettingsQuery, type AuditFilters} from '../../api/queries';
import type {components} from '../../api/schema';
import {InternalLink} from '../../internal-link';
import {type Message, useMessage} from '../../i18n/messages';
import {moderationAction, phaseLabel, routeLabel} from '../../i18n/server-labels';
import {displayStatementNumber} from '../../statement-number';
import {actorLabel} from './admin-actor';
import {csv, downloadCsv} from '../../csv';
import {AdminShell} from './admin-shell';
import {AdminTime} from './admin-time';

type Audit = components['schemas']['AdminAudit'];
type Row = Audit['events'][number];

function actionLabel(msg: Message, action: string) {
  return /^[A-Z]/.test(action) ? moderationAction(msg, action)
    : msg(`admin-log-action-${action.replaceAll('.', '-').replaceAll('_', '-')}`);
}

function targetLabel(msg: Message, {targetType: kind, targetId: id}: Row) {
  if (!id || !kind) return null;
  if (kind === 'phase') return phaseLabel(msg, id);
  if (kind === 'route') return routeLabel(msg, id);
  if (kind === 'updates_download') return msg(id === 'csv' ? 'admin-log-csv' : 'admin-log-talk-list');
  const number = kind === 'statement' ? displayStatementNumber(Number(id)) : id;
  return msg(`admin-log-target-${kind.replaceAll('_', '-')}`, number);
}

// Like all Polis exports, the file uses raw statement IDs and UTC times.
function exportRows(data: Audit, conversationId: number) {
  const text = csv([
    ['time_utc', 'actor', 'actor_kind', 'category', 'action', 'target_type', 'target_id', 'outcome'],
    ...data.events.map((row) => [row.at, row.actor, row.actorKind, row.category, row.action,
      row.targetType, row.targetId, row.outcome]),
  ]);
  downloadCsv(`consultation-${conversationId}-log-${data.page}.csv`, text);
}

export function AdminLogPage({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  const [filters, setFilters] = useState<AuditFilters>({page: 1});
  const [pending, startTransition] = useTransition();
  const {data} = useSuspenseQuery(adminAuditQuery(conversationId, filters));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  function select(next: AuditFilters) {
    startTransition(() => setFilters(next));
  }
  return <AdminShell section="log" title={msg('admin-log-title', lifecycle.conversation.title)}
    data={lifecycle} gatingType={settings.conversation.gatingType}>
    <div className="admin-page" aria-busy={pending}>
      <h1>{msg('admin-log-heading')}</h1>
      <p>{msg('admin-log-intro')}</p>
      {data.limited && <p>{msg('admin-log-site-admin')}</p>}
      <details>
        <summary>{msg('admin-log-transparency')}</summary>
        <p>{msg('admin-log-publication')}</p>
        <p>{msg('admin-log-content')}</p>
        <p>{msg('admin-log-code-privacy')}</p>
        {(!data.limited || data.categories.includes('moderation')) &&
          <InternalLink href={`/c/${lifecycle.conversation.slug}/log`}>{msg('conv-moderation-log')}</InternalLink>}
      </details>
      <div className="admin-toolbar">
        <label className="admin-sort">{msg('admin-log-category')}
          <select value={filters.category ?? ''} onChange={(event) => {
            const category = data.categories.find((key) => key === event.target.value);
            select(category ? {category, page: 1} : {page: 1});
          }}>
            <option value="">{msg('admin-log-all')}</option>
            {data.categories.map((key) => <option key={key} value={key}>{msg(`admin-log-category-${key}`)}</option>)}
          </select>
        </label>
        <label className="admin-sort">{msg('admin-log-person')}
          <select value={filters.actor ?? ''} onChange={(event) => {
            const actor = Number(event.target.value);
            select({...(filters.category ? {category: filters.category} : {}), ...(actor ? {actor} : {}), page: 1});
          }}>
            <option value="">{msg('admin-log-anyone')}</option>
            {data.actors.map(({id, name}) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <button type="button" className="admin-button" disabled={pending || !data.events.length}
          onClick={() => exportRows(data, conversationId)}>{msg('admin-log-export')}</button>
      </div>
      {data.publicModeration && <p>{msg('admin-log-redacted')}</p>}
      {data.events.length ? <div className="admin-table-wrap">
        <table className="admin-table">
          <thead><tr>
            {!data.publicModeration && <th scope="col">{msg('modlog-th-when')}</th>}
            <th scope="col">{msg('admin-log-person')}</th>
            <th scope="col">{msg('admin-log-category')}</th>
            <th scope="col">{msg('modlog-th-action')}</th>
            <th scope="col">{msg('admin-log-target')}</th>
            <th scope="col">{msg('admin-log-outcome')}</th>
          </tr></thead>
          <tbody>{data.events.map((event, index) => <tr key={index}>
            {!data.publicModeration && <td>{event.at && <AdminTime value={event.at} moment />}</td>}
            <td><bdi>{actorLabel(msg, event)}</bdi></td>
            <td>{msg(`admin-log-category-${event.category}`)}</td>
            <td>{actionLabel(msg, event.action)}</td>
            <td>{targetLabel(msg, event)}</td>
            <td>{msg(`admin-log-outcome-${event.outcome.replaceAll('_', '-')}`)}</td>
          </tr>)}</tbody>
        </table>
      </div> : <p role="status">{msg('admin-log-empty')}</p>}
      {(data.page > 1 || data.hasNext) && <div className="admin-toolbar">
        <button type="button" className="admin-button" disabled={pending || data.page === 1}
          onClick={() => select({...filters, page: data.page - 1})}>{msg('admin-log-newer')}</button>
        <span role="status">{msg('admin-log-page', data.page)}</span>
        <button type="button" className="admin-button" disabled={pending || !data.hasNext}
          onClick={() => select({...filters, page: data.page + 1})}>{msg('admin-log-older')}</button>
      </div>}
    </div>
  </AdminShell>;
}
