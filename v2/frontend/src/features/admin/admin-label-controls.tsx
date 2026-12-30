import {useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {adminCatalogQuery, deleteAdminLabel, postAdminLabel, putAdminLabel, putConversationLabels} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {useAnnounce} from './admin-announcer';
import {useRowFocus} from './admin-row-focus';
import {LabelChip, labelKind, palette, type Label} from './consultation-labels';

type Catalog = components['schemas']['AdminCatalog'];
type Row = Catalog['conversations'][number];
type Change = {send: () => Promise<components['schemas']['AdminLabelChangeResponse']['data']>; done?: () => void};
type Controls = {catalog: Catalog; csrfToken: string};

const colours = Object.keys(palette) as Label['colour'][];
const kinds = ['shared', 'site_admin'] as const;

function useLabelChange() {
  const msg = useMessage();
  const client = useQueryClient();
  const {mutate, isPending, error, reset} = useMutation({
    mutationFn: ({send}: Change) => send(),
    onError: (reason) => {
      if (reason instanceof ApiContractError && reason.code === 'stale_labels') {
        return client.invalidateQueries({queryKey: adminCatalogQuery().queryKey});
      }
    },
    onSuccess: ({catalog}, {done}) => {
      client.setQueryData(adminCatalogQuery().queryKey, catalog);
      void client.invalidateQueries({queryKey: ['admin-lifecycle']});
      done?.();
    },
  });
  const failure = error && <p role="alert">{error instanceof ApiContractError && error.code === 'duplicate_label'
    ? msg('admin-labels-duplicate') : msg('adminconv-command-failed')}</p>;
  return {mutate, isPending, failure, reset};
}

export function LabelPicker({row, catalog, csrfToken}: Controls & {row: Row}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const {mutate, isPending, failure, reset} = useLabelChange();
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  const name = search.trim();
  const query = name.toLowerCase();
  const labels = catalog.labels.filter((label) => label.name.toLowerCase().includes(query));
  const canCreate = name && !labels.some((label) => label.name.toLowerCase() === query);
  const selected = row.labels.map((label) => label.id);

  function toggle(label: Label, checked: boolean) {
    const next = checked ? selected.filter((item) => item !== label.id) : [...selected, label.id];
    mutate({
      send: () => putConversationLabels(row.id, next, selected, csrfToken),
      done: () => announce?.(checked ? msg('admin-labels-removed', label.name) : msg('admin-labels-applied', label.name)),
    });
  }

  function create(kind: Label['kind']) {
    const colour = colours[catalog.labels.length % colours.length]!;
    mutate({
      send: () => postAdminLabel({name, kind, colour, conversationId: row.id}, csrfToken),
      done: () => {
        setSearch('');
        input.current?.focus();
        announce?.(msg('admin-labels-applied', name));
      },
    });
  }

  function close() {
    setOpen(false);
    setSearch('');
    if (!isPending) reset();
  }

  function keyboard(event: KeyboardEvent<HTMLDivElement>) {
    if (!open) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      trigger.current?.focus();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const items = [...event.currentTarget.querySelectorAll<HTMLElement>('input, [role^=menuitem]')];
      const index = items.indexOf(event.target as HTMLElement);
      const step = event.key === 'ArrowDown' ? 1 : -1;
      items[(index + step + items.length) % items.length]?.focus();
    } else if (event.key === ' ' && event.target instanceof HTMLButtonElement) {
      event.preventDefault();
      event.target.click();
    }
  }

  return <div className="label-picker" onKeyDown={keyboard}
    onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}>
    <button type="button" ref={trigger} className="admin-row__text-button" aria-expanded={open}
      aria-controls={open ? id : undefined} onClick={() => open ? close() : setOpen(true)}>
      {msg('admin-labels-heading')}{' '}<span className="sr-only">{`— ${row.title}`}</span>
    </button>
    {open && <div className="label-picker__panel" id={id}>
      <input type="search" ref={input} value={search} maxLength={50}
        aria-label={msg('admin-labels-search')} placeholder={msg('admin-labels-search')}
        onChange={(event) => setSearch(event.target.value)} />
      <div role="menu" aria-label={msg('admin-labels-heading')} aria-busy={isPending}>
        {labels.map((label) => {
          const checked = selected.includes(label.id);
          return <button type="button" role="menuitemcheckbox" key={label.id} tabIndex={-1}
            aria-checked={checked} aria-disabled={isPending}
            onClick={() => { if (!isPending) toggle(label, checked); }}>
            <span className="label-picker__check" aria-hidden="true">{checked && '✓'}</span>
            <LabelChip label={label} />
          </button>;
        })}
        {canCreate && kinds.map((kind) =>
          <button type="button" role="menuitem" key={kind} tabIndex={-1}
            aria-disabled={isPending} onClick={() => { if (!isPending) create(kind); }}>
            {kind === 'shared' ? msg('admin-labels-create-shared', name) : msg('admin-labels-create-private', name)}
          </button>)}
      </div>
    </div>}
    {failure}
  </div>;
}

function EditLabel({label, count, csrfToken, onDeleted}: {
  label: Label; count: number; csrfToken: string; onDeleted: () => void;
}) {
  const msg = useMessage();
  const [draft, setDraft] = useState<Label | null>(null);
  const {mutate, isPending, failure, reset} = useLabelChange();
  const colourNames: Record<Label['colour'], string> = {
    blue: msg('admin-labels-blue'), green: msg('admin-labels-green'), purple: msg('admin-labels-purple'),
    orange: msg('admin-labels-orange'), red: msg('admin-labels-red'), teal: msg('admin-labels-teal'),
    pink: msg('admin-labels-pink'), indigo: msg('admin-labels-indigo'), lime: msg('admin-labels-lime'),
    brown: msg('admin-labels-brown'), gold: msg('admin-labels-gold'), cyan: msg('admin-labels-cyan'),
  };

  function save(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    const {name, colour, kind, description} = draft;
    const sharing = label.kind === 'site_admin' && kind === 'shared';
    if (sharing && !window.confirm(msg('admin-labels-share-confirm', name))) return;
    mutate({
      send: () => putAdminLabel(label.id, {name, colour, kind, description, shareConfirmed: sharing}, csrfToken),
      done: () => setDraft(null),
    });
  }

  function remove() {
    if (window.confirm(msg('admin-labels-delete-confirm', label.name, count))) {
      mutate({send: () => deleteAdminLabel(label.id, csrfToken), done: onDeleted});
    }
  }

  return <li className="admin-row" data-row-id={label.id}>
    <LabelChip label={draft ?? label} />
    {draft ? <form onSubmit={save} className="label-editor">
      <label className="admin-field">{msg('admin-labels-name')}
        <input required maxLength={50} value={draft.name} onChange={(e) => setDraft({...draft, name: e.target.value})} />
      </label>
      <label className="admin-field">{msg('admin-labels-kind')}
        <select value={draft.kind} onChange={(e) => setDraft({...draft, kind: e.target.value as Label['kind']})}>
          {kinds.map((kind) => <option key={kind} value={kind}>{labelKind(msg, kind)}</option>)}
        </select>
      </label>
      <label className="admin-field">{msg('admin-labels-colour')}
        <select value={draft.colour} onChange={(e) => setDraft({...draft, colour: e.target.value as Label['colour']})}>
          {colours.map((key) => <option key={key} value={key}>{colourNames[key]}</option>)}
        </select>
      </label>
      <label className="admin-field">{msg('admin-labels-description')}
        <input maxLength={255} value={draft.description}
          onChange={(e) => setDraft({...draft, description: e.target.value})} />
      </label>
      <button className="admin-row__text-button" disabled={isPending || !draft.name.trim()}>{msg('admin-save')}</button>
      <button type="button" className="admin-row__text-button" disabled={isPending}
        onClick={() => { reset(); setDraft(null); }}>{msg('common-cancel')}</button>
    </form> : <div>
      <button type="button" className="admin-row__text-button" disabled={isPending}
        onClick={() => setDraft(label)}>{msg('adminconv-edit')}{' '}<span className="sr-only">{`— ${label.name}`}</span></button>
      <button type="button" className="admin-row__text-button admin-row__text-button--danger" disabled={isPending}
        onClick={remove}>{msg('admin-labels-delete')}{' '}<span className="sr-only">{`— ${label.name}`}</span></button>
    </div>}
    {failure}
  </li>;
}

export function LabelManager({catalog, csrfToken}: Controls) {
  const msg = useMessage();
  const announce = useAnnounce();
  const {listRef, emptyRef, rowRemoved} = useRowFocus(catalog.labels.map((label) => label.id));
  const counts = new Map<number, number>();
  for (const row of catalog.conversations) {
    for (const {id} of row.labels) counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  return <details className="admin-form admin-fold">
    <summary><h2>{msg('admin-labels-heading')}</h2></summary>
    {catalog.labels.length > 0 ? <ul className="admin-rows" ref={listRef}>
      {catalog.labels.map((label) =>
        <EditLabel key={label.id} label={label} count={counts.get(label.id) ?? 0} csrfToken={csrfToken}
          onDeleted={() => {
            rowRemoved(label.id);
            announce?.(msg('admin-labels-deleted', label.name));
          }} />)}
    </ul> : <p className="admin-note" ref={emptyRef} tabIndex={-1}>{msg('admin-labels-empty')}</p>}
  </details>;
}
