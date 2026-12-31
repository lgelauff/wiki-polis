import {useMutation, useQueryClient} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {adminCatalogQuery, putDashboardListing} from '../../api/queries';
import {useDateFormat} from '../../i18n/dates';
import {useMessage} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';
import {useAnnounce} from './admin-announcer';

type Row = components['schemas']['AdminCatalog']['conversations'][number];
type Listing = components['schemas']['DashboardListing'];

export function DashboardDetails({row}: {row: Row}) {
  const msg = useMessage();
  const {date, dateTime} = useDateFormat();
  const {joined, respondents, responses, organizers, lastActionDate, phases} = row.dashboard;
  // Open participant actions already have a chip. Name the other stages here.
  const other = phases.filter((key) => !row.automaticLabels.phases.some((phase) => phase === key));
  const snapshot = row.automaticLabels.sizes;
  return <div className="dashboard-details">
    {other.length > 0 && <div>{other.map((key) => phaseLabel(msg, key)).join(' · ')}</div>}
    <div>{msg('admin-dashboard-joined', joined)}
      {snapshot && respondents !== null && responses !== null &&
        <span title={msg('admin-dashboard-counted', dateTime(snapshot.takenAt))}>
          {' · '}{msg('admin-dashboard-responses', respondents, responses)}
        </span>}
    </div>
    <div>{organizers.length ? msg('admin-dashboard-organizers', organizers.join(', ')) : msg('admin-dashboard-no-organizer')}</div>
    {lastActionDate && <div>{msg('admin-dashboard-last')}{' '}<time className="admin-time" dateTime={lastActionDate}>{date(lastActionDate)}</time></div>}
  </div>;
}

export function DashboardCodeUse({usage}: {usage: Row['dashboard']['codeUse']}) {
  const msg = useMessage();
  if (!usage) return null;
  return <div className="dashboard-details">
    <div>{msg('admin-dashboard-used', usage.used, usage.issued)}</div>
    <div>{msg('admin-dashboard-entries', usage.accepted, usage.invalid)}</div>
  </div>;
}

export function DashboardListing({row, csrfToken, onLeave}: {
  row: Row; csrfToken: string;
  /** Called when hiding or restoring moves the row to another table. */
  onLeave: (id: number) => void;
}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const client = useQueryClient();
  const {listing} = row.dashboard;
  const {mutate, isPending, isError} = useMutation({
    mutationFn: (next: Listing) => putDashboardListing(row.id, next, csrfToken),
    onSuccess: (catalog, next) => {
      if (next === 'hidden' || listing === 'hidden') {
        onLeave(row.id);
        announce?.(msg(next === 'hidden' ? 'admin-dashboard-now-hidden' : 'admin-dashboard-now-restored', row.title));
      }
      client.setQueryData(adminCatalogQuery().queryKey, catalog);
    },
  });
  if (listing === null) return null;

  function choice(next: Listing, text: string) {
    return <button type="button" className="admin-row__text-button" disabled={isPending}
      onClick={() => mutate(next)}>{text}{' '}<span className="sr-only">{`— ${row.title}`}</span></button>;
  }
  return <div>
    {listing === 'hidden' ? choice('normal', msg('admin-dashboard-restore')) : <>
      {listing === 'following' ? choice('normal', msg('admin-dashboard-unfollow'))
        : choice('following', msg('admin-dashboard-follow'))}
      {choice('hidden', msg('admin-dashboard-hide'))}
    </>}
    {isError && <p role="alert">{msg('adminconv-command-failed')}</p>}
  </div>;
}
