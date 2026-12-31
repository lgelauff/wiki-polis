import {useEffect, useRef, useState} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {adminCatalogQuery, reviewConsultationRequest} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {useAnnounce} from './admin-announcer';
import {rowName} from './admin-argument-line';
import {useRowFocus} from './admin-row-focus';

type Row = components['schemas']['OrganizerRequestRow'];
type Review = components['schemas']['OrganizerRequestReview'];
type Actions = {csrfToken: string; onStart: (row: Row) => void};

function RequestRow({row, csrfToken, onStart, onReviewed}: {
  row: Row; onReviewed: (row: Row, action: Review['action']) => void;
} & Actions) {
  const msg = useMessage();
  // Every row has the same controls: their accessible names add the request's title.
  const name = (key: string) => rowName(msg(key), row.title);
  const client = useQueryClient();
  const [reason, setReason] = useState('');
  const review = useMutation({
    mutationFn: (action: Review['action']) => reviewConsultationRequest(row.id, {action, reason}, csrfToken),
    onSuccess: (_receipt, action) => {
      onReviewed(row, action);
      return client.invalidateQueries({queryKey: adminCatalogQuery().queryKey});
    },
  });
  const reasonLabel = row.status === 'blocked' ? 'admin-proposal-reason' : 'admin-proposal-decline-reason';
  // Blocking keeps the row but takes its buttons away: focus goes to the one that is left.
  const unblock = useRef<HTMLButtonElement>(null);
  const justBlocked = row.status === 'blocked' && review.isSuccess && review.variables === 'block';
  useEffect(() => { if (justBlocked) unblock.current?.focus(); }, [justBlocked]);
  return <li className="admin-row" data-row-id={row.id}>
    <div className="admin-row__text">
      <strong><bdi>{row.title}</bdi></strong> · <bdi>{row.username}</bdi>
      <p><bdi>{row.purpose}</bdi></p>
      {row.reason && <p><bdi>{row.reason}</bdi></p>}
      <label className="admin-field">{msg(reasonLabel)}
        <input maxLength={500} aria-label={name(reasonLabel)} value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
    </div>
    <div className="admin-row__actions">
      {row.status === 'blocked'
        ? <button type="button" ref={unblock} className="admin-button" disabled={review.isPending}
            aria-label={name('admin-proposal-unblock')} onClick={() => review.mutate('unblock')}>{msg('admin-proposal-unblock')}</button>
        : <>
          <button type="button" className="admin-button" disabled={review.isPending}
            aria-label={name('admin-proposal-start')} onClick={() => onStart(row)}>{msg('admin-proposal-start')}</button>
          <button type="button" className="admin-row__text-button" disabled={review.isPending}
            aria-label={name('admin-proposal-decline')} onClick={() => {
              if (globalThis.confirm(msg('admin-proposal-decline-confirm'))) review.mutate('decline');
            }}>{msg('admin-proposal-decline')}</button>
          <button type="button" className="admin-row__text-button admin-row__text-button--danger"
            aria-label={name('admin-proposal-block')} disabled={review.isPending} onClick={() => {
              if (globalThis.confirm(msg('admin-proposal-confirm'))) review.mutate('block');
            }}>{msg('admin-proposal-block')}</button>
        </>}
    </div>
    {review.isError && <p className="admin-error" role="alert">{msg('adminconv-command-failed')}</p>}
  </li>;
}

export function OrganizerRequests({rows, ...actions}: {rows: Row[]} & Actions) {
  const msg = useMessage();
  const announce = useAnnounce();
  const {listRef, emptyRef, rowRemoved} = useRowFocus(rows.map((row) => row.id));
  // What was done to the last request: its line takes the focus when the list is gone.
  const [outcome, setOutcome] = useState<string | null>(null);
  function onReviewed(row: Row, action: Review['action']) {
    const text = msg({
      decline: 'admin-proposal-declined', block: 'admin-proposal-blocked', unblock: 'admin-proposal-unblocked',
    }[action], action === 'decline' ? row.title : row.username);
    if (action !== 'block') rowRemoved(row.id);
    setOutcome(text);
    announce?.(text);
  }
  if (!rows.length) return outcome && <p className="admin-note" ref={emptyRef} tabIndex={-1}>{outcome}</p>;
  return <details className="admin-form admin-fold">
    <summary><h2>{msg('admin-proposals', rows.filter((row) => row.status === 'pending').length)}</h2></summary>
    <ul id="organizer-requests" tabIndex={-1} className="admin-rows" ref={listRef}>
      {rows.map((row) => <RequestRow key={row.id} row={row} onReviewed={onReviewed} {...actions} />)}
    </ul>
  </details>;
}
