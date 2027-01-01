import {useId, useState, type FormEvent} from 'react';
import {useMutation} from '@tanstack/react-query';

import {createAdminReason} from '../../api/queries';
import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {displayStatementNumber} from '../../statement-number';
import {countCharacters, fitsLimit} from '../../text-rules';
import {ARGUMENT_MAX_CHARACTERS} from '../legacy/argument-mapping-panel';
import {useAnnounce} from './admin-announcer';

/** Add a reason as the organizers, in the Arguments beta (#400). Participants see it among
 *  the others, and nothing tells them where it came from. */
export function AddOrganizerReason({conversationId, selected, csrfToken, refresh}: {
  conversationId: number;
  selected: components['schemas']['AdminFeaturedSelection'][];
  csrfToken: string;
  refresh: () => void;
}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const ids = useId();
  const [featuredId, setFeaturedId] = useState(selected[0]!.featuredId);
  const [side, setSide] = useState<'pro' | 'con'>('pro');
  const [body, setBody] = useState('');
  // The chosen statement can be removed while this page is open.
  const target = selected.some((row) => row.featuredId === featuredId) ? featuredId : selected[0]!.featuredId;
  const over = Math.max(0, countCharacters(body) - ARGUMENT_MAX_CHARACTERS);
  const fits = fitsLimit(body, ARGUMENT_MAX_CHARACTERS);
  const invalid = !fits && body.trim() !== '';
  const add = useMutation({
    mutationFn: () => createAdminReason(conversationId, target, {side, body: body.trim()}, csrfToken),
    onSuccess: () => {
      setBody('');
      announce?.(msg('admin-reason-added'));
      refresh();
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (fits && !add.isPending) add.mutate();
  }
  return <section aria-labelledby={`${ids}-heading`}>
    <h2 id={`${ids}-heading`}>{msg('admin-reason-heading')}</h2>
    <p className="admin-note" id={`${ids}-note`}>{msg('admin-reason-note')}</p>
    <div className="admin-form"><form onSubmit={submit}>
      <label className="admin-field">{msg('conv-arg-featured-label')}
        <select value={target} onChange={(event) => setFeaturedId(Number(event.target.value))}>
          {selected.map((row) => <option key={row.featuredId} value={row.featuredId}>
            #{displayStatementNumber(row.statementId)} {row.text}
          </option>)}
        </select>
      </label>
      <fieldset className="access-choices">
        <legend>{msg('admin-reason-side')}</legend>
        {(['pro', 'con'] as const).map((value) => <label className="access-choice" key={value}>
          <input type="radio" name={`${ids}-side`} checked={side === value} onChange={() => setSide(value)} />
          <span>{value === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</span>
        </label>)}
      </fieldset>
      <label className="admin-field">{msg('admin-reason-text', ARGUMENT_MAX_CHARACTERS)}
        <textarea rows={3} dir="auto" value={body} aria-invalid={invalid || undefined}
          aria-describedby={invalid ? `${ids}-note ${ids}-error` : `${ids}-note`}
          onChange={(event) => setBody(event.target.value)} />
      </label>
      {invalid && <p className="admin-error" id={`${ids}-error`}>
        {over > 0 ? msg('conv-composer-over-limit', over) : msg('conv-composer-too-big')}</p>}
      {add.isError && <p className="admin-error" role="alert">{msg('adminconv-command-failed')}</p>}
      <div className="admin-form__actions">
        <button type="submit" className="admin-button admin-button--primary" disabled={!fits || add.isPending}>{msg('conv-reasons-submit')}</button>
      </div>
    </form></div>
  </section>;
}
