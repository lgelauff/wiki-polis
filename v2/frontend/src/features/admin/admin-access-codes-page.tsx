import {useId} from 'react';
import {useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {
  adminAccessCodeBatchesQuery,
  adminLifecycleQuery,
  adminSettingsQuery,
} from '../../api/queries';
import {admissionName} from './admin-invitations-page';
import {AdminSettingsFrame} from './admin-settings-page';
import {AdminTime} from './admin-time';
import {useMessage} from '../../i18n/messages';

type Batch = components['schemas']['AdminAccessCodeBatch'];

/**
 * Settings › Access codes (#544; the address is still `…/settings/vouchers`).
 *
 * The page never asks the server for a code and the server never sends one here: the
 * list is counts per batch. Only their keyed hashes are stored, so a code cannot be
 * shown again after it was made.
 *
 * The tab is in the strip only while access is by code. Reached by an old link when it
 * is not, the page says once that the codes are not in effect and shows the list muted,
 * as Invitations does.
 */
export function AdminAccessCodesPage({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(adminAccessCodeBatchesQuery(conversationId));
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const inEffect = settings.conversation.gatingType === 'voucher';
  const unavailableId = useId();
  const listHeadingId = useId();
  return (
    <AdminSettingsFrame
      conversationId={conversationId}
      gatingType={settings.conversation.gatingType}
      lifecycle={lifecycle}
      tab="vouchers"
    >
      <div className={inEffect ? undefined : 'admin-muted'}>
        {!inEffect && <p className="admin-note" id={unavailableId}>
          {msg('admin-codes-unavailable', admissionName(msg, settings.conversation))}
        </p>}
        {/* One row per batch: its label, the day it was made and three counts. Not a
            table: the counts are read per batch, not compared down a column. */}
        <section aria-labelledby={listHeadingId}
          aria-describedby={inEffect ? undefined : unavailableId}>
          <h2 id={listHeadingId}>{msg('admin-codes-list-heading')}</h2>
          {data.batches.length ? (
            <ul className="admin-rows">
              {data.batches.map((batch) => <BatchRow key={batch.id} batch={batch} />)}
            </ul>
          ) : <p className="admin-empty">{msg('admin-codes-empty')}</p>}
        </section>
      </div>
    </AdminSettingsFrame>
  );
}

function BatchRow({batch}: {batch: Batch}) {
  const msg = useMessage();
  return (
    <li className="admin-row" data-row-id={batch.id}>
      <div className="admin-row__text">
        {batch.label ?? msg('admin-codes-batch-unlabelled')}
        <span className="admin-row__suffix">
          {' · '}
          {msg('admin-codes-counts', batch.counts.unused, batch.counts.redeemed, batch.counts.withdrawn)}
        </span>
      </div>
      <div className="admin-row__counts"><AdminTime value={batch.createdAt} /></div>
    </li>
  );
}
