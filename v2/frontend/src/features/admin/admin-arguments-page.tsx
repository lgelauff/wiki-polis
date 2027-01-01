import type {components} from '../../api/schema';
import {useCallback, useMemo, useState} from 'react';
import {useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import {adminFeaturedWorkspaceQuery, adminLifecycleQuery, adminSettingsQuery} from '../../api/queries';
import {refreshContent} from './refresh-content';
import {useMessage} from '../../i18n/messages';
import {displayStatementNumber} from '../../statement-number';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {AddOrganizerReason} from './admin-add-reason';
import {ArgumentLine} from './admin-argument-line';
import {contentTabs} from './admin-content-tabs';
import {useRowFocus} from './admin-row-focus';
import {AdminShell} from './admin-shell';
import {AdminTabStrip} from './admin-tab-strip';

type Selection = components['schemas']['AdminFeaturedSelection'];

/** Show lexical similarity as a suggestion. The moderator retains the original
 *  text, authorship and ratings of each argument, including a hidden one. */
export function possibleDuplicates(items: Selection['arguments']) {
  const hints = new Map<number, Selection['arguments'][number]>();
  const normalized = items.map((item) => {
    const text = item.body.normalize('NFC').toLowerCase().replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim();
    return {item, text, words: new Set(text.split(' '))};
  }).sort((a, b) => Number(a.item.hidden) - Number(b.item.hidden));
  for (const [index, a] of normalized.entries()) {
    if (!a.text) continue;
    for (let j = 0; j < index; j++) {
      const b = normalized[j]!;
      if (a.item.side !== b.item.side) continue;
      if (a.text !== b.text) {
        if (Math.min(a.words.size, b.words.size) < 5) continue;
        let shared = 0;
        for (const word of a.words) if (b.words.has(word)) shared++;
        if (2 * shared / (a.words.size + b.words.size) < 0.85) continue;
      }
      hints.set(a.item.id, b.item);
      if (!hints.has(b.item.id)) hints.set(b.item.id, a.item);
      break;
    }
  }
  return hints;
}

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
  const [search, setSearch] = useState('');
  const [duplicates, setDuplicates] = useState(false);
  const [filter, setFilter] = useState('all');
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismiss = useCallback(() => setToast(null), []);
  const term = search.trim().toLowerCase();
  const candidates = useMemo(() => data.selected.flatMap((parent) => {
    const similar = possibleDuplicates(parent.arguments);
    return parent.arguments.map((argument) => ({parent, argument, hint: similar.get(argument.id)}));
  }), [data.selected]);
  const rows = candidates
    .filter(({argument, hint}) => (!duplicates || hint) && argument.body.toLowerCase().includes(term))
    .filter(({parent, argument}) => filter === 'all' || (argument.hidden || parent.hidden) === (filter === 'hidden'))
    .sort((a, b) => b.argument.id - a.argument.id);
  const {listRef, emptyRef, rowRemoved} = useRowFocus(rows.map(({argument}) => argument.id));
  return <AdminShell title={msg('adminconv-doc-title', lifecycle.conversation.title)}
    data={lifecycle} gatingType={settings.conversation.gatingType}
    section="content" subPage={msg('featured-arguments-label')}
    toast={<LegacyToast toast={toast} onDismiss={dismiss} />}>
    <div className="admin-page">
      <h1>{msg('admin-shell-content')}</h1>
      <AdminTabStrip label={msg('admin-content-tabs-aria')} tabs={contentTabs(conversationId, msg)} current="arguments" />
      {data.capabilities?.addReasons && data.selected.length > 0 && <AddOrganizerReason
        conversationId={conversationId} selected={data.selected} csrfToken={csrfToken}
        refresh={() => refreshContent(client, conversationId, lifecycle.conversation.slug)} />}
      {data.selected.some((parent) => parent.arguments.length > 0) ? <>
        <div className="admin-toolbar">
          <label className="admin-sort">{msg('admin-argument-search')}
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
          </label>
          <label className="checkbox-label">
            <input type="checkbox" checked={duplicates} onChange={(event) => setDuplicates(event.target.checked)} />
            {msg('admin-argument-duplicates')}
          </label>
          <label className="admin-sort">{msg('admin-arguments-filter')}
            <select value={filter} onChange={(event) => setFilter(event.target.value)}>
              <option value="all">{msg('admin-arguments-all')}</option>
              <option value="visible">{msg('admin-arguments-visible')}</option>
              <option value="hidden">{msg('admin-arguments-hidden')}</option>
            </select>
          </label>
        </div>
        {duplicates && <p className="admin-note">{msg('admin-argument-duplicate-help')}</p>}
        {rows.length ? <ul className="admin-rows" ref={listRef}>
          {rows.map(({parent, argument, hint}) => <li key={argument.id} data-row-id={argument.id} className="admin-row">
            <div className="admin-row__context">
              #{displayStatementNumber(parent.statementId)} <bdi>{parent.text}</bdi>
              {parent.hidden && <> · {msg('admin-arguments-parent-hidden')}</>}
            </div>
            <div className="admin-row__sub">
              <span className="admin-row__id">#{argument.id}</span>{' '}
              <ArgumentLine argument={argument} conversationId={conversationId} csrfToken={csrfToken}
                duplicateOf={duplicates && hint && !hint.hidden && !parent.hidden ? hint.id : undefined}
                refresh={() => refreshContent(client, conversationId, lifecycle.conversation.slug)}
                onDone={(change) => {
                  // Hiding or unhiding takes the row off the list only under the other filter;
                  // under a hidden statement an argument counts as hidden either way.
                  if (change === 'deleted' || (filter !== 'all' && !parent.hidden)) rowRemoved(argument.id);
                }}
                showError={(message) => setToast({id: Date.now(), category: 'error', message})} />
              {hint && <p className="admin-row__note">#{hint.id} · {msg('admin-argument-similar', hint.body)}</p>}
            </div>
          </li>)}
        </ul> : <p className="admin-empty" role="status" ref={emptyRef} tabIndex={-1}>{msg('admin-arguments-empty')}</p>}
      </> : <p className="admin-empty" ref={emptyRef} tabIndex={-1}>{msg('featured-no-args')}</p>}
    </div>
  </AdminShell>;
}
