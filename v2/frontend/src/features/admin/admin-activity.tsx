import {useId, useRef, useState} from 'react';
import {useQuery} from '@tanstack/react-query';

import {adminActivityQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {useDateFormat} from '../../i18n/dates';
import {useLocale, useMessage} from '../../i18n/messages';
import {formatCount} from '../../i18n/numbers';
import {phaseLabel} from '../../i18n/server-labels';
import {AdminTime} from './admin-time';

type Activity = components['schemas']['AdminActivity'];
type ActivityEvent = Activity['events'][number];
type Point = Activity['points'][number];
type Round = 'explore' | 'informed';

const eventLabel: Record<ActivityEvent['kind'], string> = {
  advance: 'adminconv-activity-advance',
  phases: 'adminconv-activity-phases',
  schedule: 'adminconv-activity-schedule',
  cancel: 'adminconv-activity-cancel',
  automatic: 'adminconv-activity-automatic',
  blocked: 'adminconv-activity-blocked',
  archive: 'adminconv-activity-archive',
  reopen: 'adminconv-activity-reopen',
  close: 'adminconv-activity-close',
  pause: 'adminconv-activity-pause',
  resume: 'adminconv-activity-resume',
  freeze: 'adminconv-activity-freeze',
  reminder: 'adminconv-activity-reminder',
};

type Marker = {position: number; events: ActivityEvent[]};

// Nearby events share a button to keep every control reachable, including on narrow screens.
// Each event keeps its own date and time inside the pop-up.
function groupEvents(events: ActivityEvent[], x: (day: string) => number) {
  const groups: Marker[] = [];
  for (const event of events) {
    const position = x(event.at.slice(0, 10));
    const previous = groups.at(-1);
    if (previous && position - previous.position < 12) previous.events.push(event);
    else groups.push({position, events: [event]});
  }
  return groups;
}

function EventMarker({position, events}: Marker) {
  const msg = useMessage();
  const locale = useLocale();
  const {date} = useDateFormat();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const label = msg('adminconv-activity-open', events.length, date(events[0]!.at));
  function dismiss() {
    setOpen(false);
    trigger.current?.focus();
  }
  return <div onBlur={(event) => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    <button type="button" className="activity-marker" style={{insetInlineStart: `${position}%`}}
      ref={trigger} aria-haspopup="dialog" aria-expanded={open} aria-label={label}
      aria-controls={open ? id : undefined} onClick={() => setOpen(!open)}>
      {formatCount(locale, events.length)}
    </button>
    {open && <div role="dialog" id={id} aria-label={label} className="activity-popup"
      tabIndex={-1} style={{insetInlineStart: `${position}%`, transform: `translateX(-${position}%)`}}
      onKeyDown={(event) => {if (event.key === 'Escape') dismiss();}}>
      <div dir="auto">
        <button type="button" autoFocus className="btn-ghost" onClick={dismiss}>{msg('base-dismiss')}</button>
        <ol>
          {events.map((event, index) => <li key={index}>
            <strong>{msg(eventLabel[event.kind])}</strong>
            {event.phases.length > 0 && <> · {event.phases.map((key) => phaseLabel(msg, key)).join(' · ')}</>}
            <div><AdminTime value={event.at} moment /> · <bdi>{event.actor ?? msg(
              event.actorKind === 'system' ? 'adminconv-activity-system' :
              event.actorKind === 'site_admin' ? 'adminconv-activity-admin' : 'adminconv-activity-unknown',
            )}</bdi></div>
          </li>)}
        </ol>
      </div>
    </div>}
  </div>;
}

type Series = {label: string; read: (point: Point) => number};

// Each UTC day is an end-of-day snapshot. Carry its total forward to the next
// recorded day instead of inventing a steady stream of joins or votes in between.
function Plot({points, series, x, markers}: {
  points: Point[]; series: Series[]; x: (day: string) => number; markers: number[];
}) {
  const locale = useLocale();
  const latest = points.at(-1)!;
  const max = Math.max(...series.map(({read}) => read(latest)));
  function stepPath(read: Series['read']) {
    const y = (point: Point) => 100 - 100 * read(point) / (max || 1);
    const changes = points.slice(1).map((point) => `H${x(point.day)} V${y(point)}`);
    return `M0 ${y(points[0]!)} ${changes.join(' ')} H100`;
  }
  return <>
    <div className="activity-legend" dir="auto">
      {series.map(({label, read}) => <span key={label}>{label} <strong>{formatCount(locale, read(latest))}</strong></span>)}
    </div>
    <div className="activity-plot" aria-hidden="true">
      {max > 0 && <span>{formatCount(locale, max)}</span>}
      <span>{formatCount(locale, 0)}</span>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none">
        {markers.map((position) => <line key={position} x1={position} x2={position} y2={100} />)}
        {series.map(({label, read}) => <path key={label} d={stepPath(read)} />)}
      </svg>
    </div>
  </>;
}

function ActivityChart({data}: {data: Activity}) {
  const msg = useMessage();
  const locale = useLocale();
  const {date} = useDateFormat();
  const [selected, setSelected] = useState<Round>('explore');
  const round = data.informedVisible ? selected : 'explore';
  const {points, events} = data;
  const first = points[0]!.day;
  const last = points.at(-1)!.day;
  const start = Date.parse(first);
  const span = Date.parse(last) - start;
  const x = (day: string) => span ? 100 * (Date.parse(day) - start) / span : 50;
  const markers = [...new Set(events.map((event) => x(event.at.slice(0, 10))))];
  const available = points.every((point) => point[round] !== null);
  const people: Series[] = [{label: msg('adminconv-activity-joined'), read: (point) => point.joined}];
  const votes: Series[] = [];
  if (available) {
    people.push({label: msg('adminconv-activity-responded'), read: (point) => point[round]!.responded});
    votes.push({label: msg('adminconv-activity-votes'), read: (point) => point[round]!.responses});
  }
  const columns = [...people, ...votes];
  return <>
    {data.informedVisible && <label className="admin-sort">{msg('adminconv-activity-round')}
      <select value={round} onChange={(event) => setSelected(event.target.value as Round)}>
        <option value="explore">{phaseLabel(msg, 'submission')}</option>
        <option value="informed">{phaseLabel(msg, 'informed_voting')}</option>
      </select>
    </label>}
    <p>{msg('adminconv-activity-caption', phaseLabel(msg, round === 'explore' ? 'submission' : 'informed_voting'))}</p>
    {!available && <p role="status">{msg('adminconv-activity-no-votes')}</p>}
    {events.length > 0 && <p>{msg('adminconv-activity-events')}</p>}
    <div className="activity-scroll" dir="ltr">
      <div className="activity-charts">
        <Plot points={points} x={x} markers={markers} series={people} />
        {available && <Plot points={points} x={x} markers={markers} series={votes} />}
        {events.length > 0 && <div className="activity-axis">
          {groupEvents(events, x).map((group) => <EventMarker key={group.position} {...group} />)}
        </div>}
        <div className="activity-dates"><span>{date(first)}</span>{first !== last && <span>{date(last)}</span>}</div>
      </div>
    </div>
    <details>
      <summary>{msg('adminconv-activity-table')}</summary>
      <div className="activity-scroll admin-page">
        <table className="admin-table">
          <thead><tr><th scope="col">{msg('adminconv-activity-day')}</th>
            {columns.map(({label}) => <th key={label} scope="col">{label}</th>)}
          </tr></thead>
          <tbody>{points.map((point) => <tr key={point.day}>
            <th scope="row">{date(point.day)}</th>
            {columns.map(({label, read}) => <td key={label} className="admin-num">{formatCount(locale, read(point))}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </>;
}

export function AdminActivity({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  const {data, isPending, isError} = useQuery(adminActivityQuery(conversationId));
  return <section className="console-section admin-activity">
    <h2>{msg('adminconv-activity-title')}</h2>
    {isPending ? <p role="status">{msg('common-loading')}</p> : isError || !data.points.length
      ? <p role="status">{msg('adminconv-activity-unavailable')}</p>
      : <ActivityChart data={data} />}
  </section>;
}
