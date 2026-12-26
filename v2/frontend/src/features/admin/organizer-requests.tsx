import {useState} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {adminCatalogQuery, reviewConsultationRequest} from '../../api/queries';
import {useMessage} from '../../i18n/messages';

type Row = components['schemas']['OrganizerRequestRow'];
type Review = components['schemas']['OrganizerRequestReview'];
type Actions = {csrfToken: string; onStart: (row: Row) => void};

function RequestRow({row, csrfToken, onStart}: {row: Row} & Actions) {
  const msg = useMessage();
  const client = useQueryClient();
  const [reason, setReason] = useState('');
  const review = useMutation({
    mutationFn: (action: Review['action']) => reviewConsultationRequest(row.id, {action, reason}, csrfToken),
    onSuccess: () => client.invalidateQueries({queryKey: adminCatalogQuery().queryKey}),
  });
  return <li className="admin-row">
    <div className="admin-row__text">
      <strong><bdi>{row.title}</bdi></strong> · <bdi>{row.username}</bdi>
      <p><bdi>{row.purpose}</bdi></p>
      {row.reason && <p><bdi>{row.reason}</bdi></p>}
      <label className="admin-field">{msg('admin-proposal-reason')}
        <input maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
    </div>
    <div className="admin-row__actions">
      {row.status === 'blocked'
        ? <button type="button" className="admin-button" disabled={review.isPending}
            onClick={() => review.mutate('unblock')}>{msg('admin-proposal-unblock')}</button>
        : <>
          <button type="button" className="admin-button" disabled={review.isPending}
            onClick={() => onStart(row)}>{msg('admin-proposal-start')}</button>
          <button type="button" className="admin-row__text-button" disabled={review.isPending}
            onClick={() => review.mutate('decline')}>{msg('admin-proposal-decline')}</button>
          <button type="button" className="admin-row__text-button admin-row__text-button--danger"
            disabled={review.isPending} onClick={() => {
              if (globalThis.confirm(msg('admin-proposal-confirm'))) review.mutate('block');
            }}>{msg('admin-proposal-block')}</button>
        </>}
    </div>
    {review.isError && <p className="admin-error" role="alert">{msg('adminconv-command-failed')}</p>}
  </li>;
}

export function OrganizerRequests({rows, ...actions}: {rows: Row[]} & Actions) {
  const msg = useMessage();
  if (!rows.length) return null;
  return <details className="admin-form admin-fold">
    <summary><h2>{msg('admin-proposals', rows.filter((row) => row.status === 'pending').length)}</h2></summary>
    <ul id="organizer-requests" tabIndex={-1} className="admin-rows">{rows.map((row) => <RequestRow key={row.id} row={row} {...actions} />)}</ul>
  </details>;
}
