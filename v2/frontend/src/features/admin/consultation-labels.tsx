import {useEffect, useMemo, useRef} from 'react';
import {useLocation, useNavigate} from 'react-router-dom';

import type {components} from '../../api/schema';
import {useDateFormat} from '../../i18n/dates';
import {useMessage, type Message} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';
import {useAnnounce} from './admin-announcer';

export type Label = components['schemas']['ConsultationLabel'];
type Automatic = components['schemas']['AutomaticLabels'];
type Row = {labels: Label[]; automaticLabels: Automatic};
type Phase = Automatic['phases'][number];
type Group = Exclude<keyof NonNullable<Automatic['sizes']>, 'takenAt'>;
type Filter = (key: string) => void;

export const palette = {
  blue: '#175cab', green: '#137645', purple: '#7538a5', orange: '#e98924',
  red: '#ae2736', teal: '#006f73', pink: '#d95893', indigo: '#4338a3',
  lime: '#98bf37', brown: '#80442b', gold: '#edbd32', cyan: '#41bfd1',
} satisfies Record<Label['colour'], string>;

/** WCAG relative luminance. Choose the higher contrast of black and white. */
export function foreground(hex: string) {
  function linear(index: number) {
    const value = Number.parseInt(hex.slice(index, index + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  }
  const luminance = 0.2126 * linear(1) + 0.7152 * linear(3) + 0.0722 * linear(5);
  return (luminance + 0.05) ** 2 >= 0.05 * 1.05 ? '#000000' : '#ffffff';
}

// Stable URL values across interface languages. Escape only names in a reserved namespace.
const manualKey = (name: string) => /^(auto|manual):/.test(name) ? `manual:${name}` : name;

function phaseText(msg: Message, phase: Phase) {
  return msg('admin-labels-active', phase === 'informed_voting'
    ? msg('admin-labels-informed') : phaseLabel(msg, phase).toLowerCase());
}

function sizeText(msg: Message, group: Group, n: number) {
  switch (group) {
    case 'participants': return msg('admin-labels-participants', n);
    case 'statements': return msg('admin-labels-statements', n);
    case 'responses': return msg('admin-labels-responses', n);
  }
}

function sizeHelp(msg: Message, group: Group) {
  switch (group) {
    case 'participants': return msg('admin-labels-participants-help');
    case 'statements': return msg('admin-labels-statements-help');
    case 'responses': return msg('admin-labels-responses-help');
  }
}

function filterFor(key: string, msg: Message) {
  const size = /^auto:(participants|statements|responses):(\d+)$/.exec(key);
  if (size) {
    const group = size[1] as Group;
    const min = Number(size[2]);
    return {name: sizeText(msg, group, min),
      matches: (row: Row) => (row.automaticLabels.sizes?.[group] ?? 0) >= min};
  }
  if (/^auto:(submission|argument_mapping|informed_voting)$/.test(key)) {
    const phase = key.slice(5) as Phase;
    return {name: phaseText(msg, phase), matches: (row: Row) => row.automaticLabels.phases.includes(phase)};
  }
  return {name: key.replace(/^manual:/, ''),
    matches: (row: Row) => row.labels.some((label) => manualKey(label.name) === key)};
}

function filterLocation({search, hash}: {search: string; hash: string}, keys: string[]) {
  const params = new URLSearchParams(search);
  params.delete('label');
  for (const key of new Set(keys)) params.append('label', key);
  return {search: params.toString(), hash};
}

/** Apply the same bookmarkable AND filter to the site dashboard and Admin home. */
export function useLabelFilter<T extends Row>(rows: T[], labels?: Label[]) {
  const msg = useMessage();
  const navigate = useNavigate();
  const location = useLocation();
  const keys = useMemo(() => [...new Set(new URLSearchParams(location.search).getAll('label'))],
    [location.search]);
  const filters = keys.map((key) => filterFor(key, msg));
  const filtered = rows.filter((row) => filters.every(({matches}) => matches(row)));

  // Follow edits by ID in the full site catalog. A stale bookmark or an empty
  // result on its own must never silently broaden the user's filter.
  const previous = useRef(labels);
  useEffect(() => {
    const before = previous.current;
    previous.current = labels;
    if (!before || !labels || before === labels || !keys.length) return;
    const updated = keys.flatMap((key) => {
      const old = before.find((label) => manualKey(label.name) === key);
      if (!old) return [key];
      const current = labels.find((label) => label.id === old.id);
      return current ? [manualKey(current.name)] : [];
    });
    if (updated.length !== keys.length || updated.some((key, index) => key !== keys[index])) {
      navigate(filterLocation(location, updated), {replace: true});
    }
  }, [labels, keys, location, navigate]);

  function set(next: string[]) {
    navigate(filterLocation(location, next));
  }
  return {
    filtered,
    filter: (key: string) => { if (!keys.includes(key)) set([...keys, key]); },
    bar: filters.length > 0 && <ActiveFilters names={filters.map(({name}) => name).join(', ')}
      empty={!filtered.length} clear={() => set([])} />,
  };
}

function ActiveFilters({names, empty, clear}: {names: string; empty: boolean; clear: () => void}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const text = empty ? msg('admin-labels-no-matches', names) : msg('admin-labels-filtering', names);
  useEffect(() => { announce?.(text); }, [announce, text]);
  return <div className="consultation-labels">
    {text}
    <button className="admin-row__text-button" type="button" onClick={clear}>
      {msg('admin-labels-clear')}
    </button>
  </div>;
}

export function labelKind(msg: Message, kind: Label['kind'] | 'automatic') {
  switch (kind) {
    case 'shared': return msg('admin-labels-shared');
    case 'site_admin': return msg('admin-labels-site-admin');
    case 'automatic': return msg('admin-labels-automatic');
  }
}

type ChipData = Pick<Label, 'name' | 'kind' | 'colour' | 'description'>
  | {kind: 'automatic'; name: string; description: string};

export function LabelChip({label, onFilter}: {label: ChipData; onFilter?: (() => void) | undefined}) {
  const msg = useMessage();
  const kind = labelKind(msg, label.kind);
  const colour = label.kind !== 'automatic' && palette[label.colour];
  const props = {
    className: `consultation-label consultation-label--${label.kind}`,
    title: label.description || kind,
    style: colour ? {borderColor: colour, ...(label.kind === 'shared'
      ? {backgroundColor: colour, color: foreground(colour)} : {})} : undefined,
  };
  const contents = <>
    {label.kind === 'site_admin' &&
      <svg width="12" height="14" viewBox="0 0 12 14" stroke="currentColor" fill="none" aria-hidden="true">
        <title>{msg('admin-labels-private')}</title>
        <rect x="1" y="6" width="10" height="7" rx="1" />
        <path d="M3 6V4a3 3 0 0 1 6 0v2" />
      </svg>}
    <bdi>{label.name}</bdi>
  </>;
  return onFilter
    ? <button type="button" {...props} aria-label={msg('admin-labels-filter-by', label.name)}
        aria-description={kind} onClick={onFilter}>{contents}</button>
    : <span {...props} role="img" aria-label={msg('admin-labels-name-kind', label.name, kind)}>{contents}</span>;
}

export function ConsultationLabels({row, filter}: {row: Row; filter?: Filter}) {
  const msg = useMessage();
  const {dateTime} = useDateFormat();
  const {phases, sizes} = row.automaticLabels;
  const action = (key: string) => filter && (() => filter(key));
  function automatic(key: string, name: string, description: string) {
    return <LabelChip key={key} onFilter={action(key)} label={{name, kind: 'automatic', description}} />;
  }
  return <div className="consultation-labels">
    {row.labels.map((label) => <LabelChip key={label.id} label={label} onFilter={action(manualKey(label.name))} />)}
    {phases.map((phase) => automatic(`auto:${phase}`, phaseText(msg, phase), msg('admin-labels-phase-help')))}
    {sizes ? (['participants', 'statements', 'responses'] as const).map((group) => {
      const n = sizes[group];
      return n && automatic(`auto:${group}:${n}`, sizeText(msg, group, n),
        msg('admin-labels-snapshot', sizeHelp(msg, group), dateTime(sizes.takenAt)));
    }) : <span className="admin-count">{msg('admin-labels-unavailable')}</span>}
  </div>;
}
