import {useMutation} from '@tanstack/react-query';

import {deleteAdminFeaturedArgument, putAdminFeaturedArgument} from '../../api/queries';
import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {useAnnounce} from './admin-announcer';
import {AdminTime} from './admin-time';

/** The start of a text, to tell one row's buttons from the next one's: every row has the
 *  same Remove, Hide and Delete, so their accessible names carry this after the visible
 *  word (which stays first, as the name a voice-control user says). */
function excerpt(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > 60 ? `${flat.slice(0, 59)}…` : flat;
}

/** A row control's accessible name: its visible word, then what it acts on. An attribute,
 *  not hidden text: hidden text is still text, so a row read without the stylesheet (a
 *  reader view, a translation, a copy) showed each argument again after its own (#758). */
export function rowName(word: string, target: string): string {
  return `${word} — ${target}`;
}

export function ArgumentLine({argument, duplicateOf, conversationId, csrfToken, refresh, showError, onDone}: {
  duplicateOf?: number | undefined;
  argument: components['schemas']['AdminFeaturedSelection']['arguments'][number];
  conversationId: number;
  csrfToken: string;
  refresh: () => void;
  showError: (message: string) => void;
  /** Called before the list is read again, so the page can move focus off a leaving row. */
  onDone?: (change: 'hidden' | 'unhidden' | 'deleted') => void;
}) {
  const msg = useMessage();
  const announce = useAnnounce();
  function done(change: 'hidden' | 'unhidden' | 'deleted') {
    onDone?.(change);
    announce?.(msg(`admin-argument-${change}`, argument.id));
    refresh();
  }
  const callbacks = {
    onError: (error: Error) => {
      if (error instanceof ApiContractError && error.code === 'argument_not_found') {
        onDone?.('deleted');
        refresh();
        showError(msg('admin-argument-changed'));
      } else showError(msg('adminconv-command-failed'));
    },
  };
  const visibility = useMutation({
    mutationFn: (keep?: number) => putAdminFeaturedArgument(
      conversationId, argument.id, keep === undefined
        ? {hidden: !argument.hidden}
        : {hidden: true, duplicateOf: keep}, csrfToken,
    ),
    onSuccess: (_receipt, keep) => done(keep === undefined && argument.hidden ? 'unhidden' : 'hidden'),
    ...callbacks,
  });
  const deletion = useMutation({
    mutationFn: () => deleteAdminFeaturedArgument(conversationId, argument.id, csrfToken),
    onSuccess: () => done('deleted'),
    ...callbacks,
  });
  const busy = visibility.isPending || deletion.isPending;
  return <>
    <span className="admin-row__suffix">
      {argument.side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}
    </span>
    {' '}<span>{argument.body}</span>{' '}
    <span className="admin-row__suffix">
      {argument.byOrganizers ? msg('report-families-seed') : argument.proposerPseudonym ?? '—'}
      {argument.createdAt && <>{' · '}<AdminTime value={argument.createdAt} /></>}
      {argument.hidden && <>{' · '}{msg('featured-arg-hidden')}</>}
    </span>
    <span className="admin-row__actions">
      <button type="button" className="admin-row__text-button" disabled={busy}
        aria-label={rowName(argument.hidden ? msg('featured-arg-unhide') : msg('featured-arg-hide'), excerpt(argument.body))}
        onClick={() => visibility.mutate()}>
        {argument.hidden ? msg('featured-arg-unhide') : msg('featured-arg-hide')}
      </button>
      {duplicateOf !== undefined && !argument.hidden &&
        <button type="button" className="admin-row__text-button" disabled={busy}
          onClick={() => visibility.mutate(duplicateOf)}>
          {msg('admin-argument-hide-duplicate', argument.id, duplicateOf)}
        </button>}
      {/* Red and confirmed: deleting an argument and its ratings cannot be undone. */}
      <button type="button" className="admin-row__text-button admin-row__text-button--danger"
        disabled={busy}
        aria-label={rowName(msg('featured-arg-delete'), excerpt(argument.body))}
        onClick={() => {
          if (globalThis.confirm(msg('featured-arg-delete-confirm'))) deletion.mutate();
        }}>
        {msg('featured-arg-delete')}
      </button>
    </span>
  </>;
}
