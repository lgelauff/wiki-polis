import {useCallback, useEffect, useState} from 'react';
import {useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {
  adminLifecycleQuery,
  adminSettingsQuery,
  adminStatementWorkspaceQuery,
} from '../../api/queries';
import {refreshContent} from './refresh-content';
import {useMessage, type Message} from '../../i18n/messages';
import {type BasedOnEntry, flatEntries, sortByFamily} from './admin-based-on';
import {AdminShell} from './admin-shell';
import {useAnnouncer} from './admin-announcer';
import {moveInWorkspace, StatementActions} from './admin-statement-actions';
import {FamilyContext, StatementProvenance, familyIndent} from './admin-provenance';
import {AdminTabStrip, type SectionTab} from './admin-tab-strip';
import {moderationTabs} from './admin-moderation-tabs';
import {useRowFocus} from './admin-row-focus';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {displayStatementNumber} from '../../statement-number';

type Statement = components['schemas']['AdminStatement'];
type Workspace = components['schemas']['AdminStatementWorkspace'];
type Status = Statement['moderation'];

/** The three positions of the queue's state switch: which statements it shows. The glyph
 *  is the state itself (✓ approved, ○ waiting, ✕ hidden), so it names itself on hover and
 *  to a screen reader rather than reading as a bare symbol. */
type Position = 'approved' | 'unmoderated' | 'hidden';

const POSITIONS: {id: Position; glyph: string; key: string}[] = [
  {id: 'approved', glyph: '✓', key: 'admin-moderation-state-approved'},
  {id: 'unmoderated', glyph: '○', key: 'admin-moderation-state-unmoderated'},
  {id: 'hidden', glyph: '✕', key: 'admin-moderation-state-hidden'},
];

/** Which workspace list each position shows. "Unmoderated" is the pending list: a statement
 *  nobody has looked at yet. */
const LIST: Record<Position, 'approved' | 'pending' | 'hidden'> = {
  approved: 'approved',
  unmoderated: 'pending',
  hidden: 'hidden',
};

/** What is said when a statement has moved to a list. */
const MOVED: Record<Status, string> = {
  approved: 'admin-moderation-statement-approved',
  hidden: 'admin-moderation-statement-hidden',
  pending: 'admin-moderation-statement-unmoderated',
};

const EMPTY: Record<Position, string> = {
  approved: 'stmts-approved-empty',
  unmoderated: 'admin-moderation-queue-empty',
  hidden: 'stmts-hidden-empty',
};

/** "Oldest first" works the queue in the order statements arrived; "Based on" sorts by
 *  family, biggest first, each rewording under the statement it rewords (`sortByFamily`,
 *  over all three lists). Both sort what is already loaded; nothing is refetched. */
type Sort = 'oldest' | 'based-on';

function sortStatements(rows: Statement[], all: Statement[], sort: Sort): BasedOnEntry<Statement>[] {
  if (sort === 'based-on') return sortByFamily(rows, all);
  return flatEntries([...rows].sort((left, right) => {
    if (left.waitingSince || right.waitingSince) {
      const byArrival = (left.waitingSince ?? '').localeCompare(right.waitingSince ?? '');
      if (byArrival) return byArrival;
    }
    return left.id - right.id;
  }));
}

function errorMessage(error: Error, msg: Message): string {
  return error instanceof ApiContractError ? error.message : msg('adminconv-command-failed');
}

function waitingTime(msg: Message, since: string, now: number) {
  const minutes = Math.floor((now - Date.parse(since)) / 60000);
  if (minutes < 1) return msg('admin-waiting-new');
  if (minutes < 60) return msg('admin-waiting-minutes', minutes);
  if (minutes < 1440) return msg('admin-waiting-hours', Math.floor(minutes / 60));
  return msg('admin-waiting-days', Math.floor(minutes / 1440));
}

/** One statement as one row: the text, its number, where it came from, and what can be
 *  done to it.
 *
 *  The number is a muted suffix, not a column of its own: it is how a moderator refers to a
 *  statement ("↳ #12", Featured's add by number), and it is in the accessible name of each
 *  action, so the visible "#12" is also what a voice-control user says. Approve and Hide
 *  are icon-only (a check and a cross) because they are the two ends of one decision and
 *  the same two words on every row are noise; the words live in the accessible name and in
 *  the tooltip. */
function QueueRow({conversationId, statement, now, depth, context, csrfToken, move, onError}: {
  conversationId: number;
  statement: Statement;
  now: number;
  depth: number;
  context: Statement | null;
  csrfToken: string;
  move: (statement: Statement, status: Status) => void;
  onError: (message: string) => void;
}) {
  const msg = useMessage();
  const source = statement.provenance;
  return (
    <li className="admin-row" data-row-id={statement.id}>
      {context && <FamilyContext original={context} />}
      <div className="admin-row__text" style={familyIndent(depth)}>
        {statement.text}
        <span className="admin-row__suffix">{` #${displayStatementNumber(statement.id)}`}</span>
        {statement.waitingSince && <span className="admin-row__suffix">
          {' · '}{waitingTime(msg, statement.waitingSince, now)}
        </span>}
        {source && (
          <StatementProvenance provenance={source}
            href={`/admin/conversations/${conversationId}/content/statements#statement-${source.derivedFromId}`} />
        )}
      </div>
      <StatementActions conversationId={conversationId} statement={statement}
        csrfToken={csrfToken} onMoved={move}
        onError={(error) => onError(errorMessage(error, msg))} />
    </li>
  );
}

export function AdminModerationQueuePage({conversationId, csrfToken}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const options = adminStatementWorkspaceQuery(conversationId);
  const {data} = useSuspenseQuery(options);
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const [position, setPosition] = useState<Position>('unmoderated');
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (position !== 'unmoderated' || !data.statements.pending.length) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, [position, data.statements.pending.length]);
  const [sort, setSort] = useState<Sort>('oldest');
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismissToast = useCallback(() => setToast(null), []);
  const announcer = useAnnouncer();
  const tabs: SectionTab[] = moderationTabs(conversationId, msg);
  const entries = sortStatements(data.statements[LIST[position]], [
    ...data.statements.approved, ...data.statements.pending, ...data.statements.hidden,
  ], sort);
  const rows = entries.map((entry) => entry.row);
  const {listRef, emptyRef, rowRemoved} = useRowFocus(rows.map((row) => row.id));

  function notify(category: LegacyToastMessage['category'], message: string) {
    setToast({id: Date.now(), category, message});
  }

  function move(statement: Statement, status: Status) {
    if (status !== LIST[position]) rowRemoved(statement.id);
    // The row leaves the list (or its glyph greys out); this says what happened, and is
    // said again when the next statement gets the same answer.
    announcer.announce(msg(MOVED[status], displayStatementNumber(statement.id)));
    // The receipt names the new state, so the row moves between the lists rather than
    // refetching: the queue keeps its scroll position and its sort while a moderator works.
    queryClient.setQueryData<Workspace>(options.queryKey, moveInWorkspace(statement, status));
    refreshContent(queryClient, conversationId, data.conversation.slug, {updatedStatements: true});
  }


  return (
    <AdminShell
      title={msg('adminconv-doc-title', lifecycle.conversation.title)}
      data={lifecycle}
      gatingType={settings.conversation.gatingType}
      section="moderation"
      subPage={msg('admin-moderation-queue')}
      toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
      announcer={announcer}
    >
      <div className="admin-page">
        <h1>{msg('admin-shell-moderation')}</h1>
        <AdminTabStrip label={msg('admin-shell-moderation')} tabs={tabs} current="queue" />
        <p className="admin-note">{msg('admin-moderation-queue-help')}</p>

        <div className="admin-toolbar">
          {/* Not a labelled group: the three positions are three toggle buttons, each
              naming itself, so there is no group question for a screen reader to ask. */}
          <div className="admin-switch">
            {POSITIONS.map((item) => (
              <button
                key={item.id}
                type="button"
                className="admin-switch__position"
                aria-pressed={position === item.id}
                title={msg(item.key)}
                onClick={() => setPosition(item.id)}
              >
                <span aria-hidden="true">{item.glyph}</span>
                <span className="sr-only">{msg(item.key)}</span>
              </button>
            ))}
          </div>
          <label className="admin-sort">
            {msg('admin-moderation-sort-aria')}
            <select value={sort} onChange={(event) => setSort(event.target.value as Sort)}>
              <option value="oldest">{msg('admin-moderation-sort-oldest')}</option>
              <option value="based-on">{msg('admin-moderation-sort-based-on')}</option>
            </select>
          </label>
        </div>

        {/* The workspace answers 200 with empty lists when the voting service could not be
            read; that is not an empty queue, so it says what the Statements page says. */}
        {!data.dataAvailability.statements ? (
          <p className="admin-empty" role="alert">{msg('flash-load-statements-failed')}</p>
        ) : rows.length ? (
          <ul className="admin-rows" ref={listRef}>
            {entries.map(({row: statement, depth, context}) => (
              <QueueRow
                key={statement.id}
                now={now}
                conversationId={conversationId}
                statement={statement}
                depth={depth}
                context={context}
                csrfToken={csrfToken}
                move={move}
                onError={(message) => notify('error', message)}
              />
            ))}
          </ul>
        ) : (
          // Each position says what it is empty of: nothing waiting is not the same news as
          // nothing approved.
          <p className="admin-empty" ref={emptyRef} tabIndex={-1}>{msg(EMPTY[position])}</p>
        )}
      </div>
    </AdminShell>
  );
}