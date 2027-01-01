import {useEffect, useRef, useState, type FormEvent} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {createArgument, putAdminFeaturedArgument, putReasonsDone, putReasonTick, reasonsQuery} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {maintenanceCopy} from '../../maintenance';
import {countCharacters, fitsLimit} from '../../text-rules';
import {accessLostRefusalCopy} from './access-lost';
import {ARGUMENT_MAX_CHARACTERS, Circle} from './argument-mapping-panel';
import {ArgumentColumn, ArgumentPanel} from './consultation-cards';
import {LegacyContentFlag} from './legacy-content-flag';
import {consentRefusalCopy, useClearedByConsent} from './practice-consent';

type Reasons = components['schemas']['ReasonList'];
type Statement = components['schemas']['ReasonStatement'];
type Reason = components['schemas']['ReasonItem'];
type SideName = 'pro' | 'con';
type Context = {data: Reasons; csrfToken: string};

function errorCopy(msg: Message, error: Error): string {
  return accessLostRefusalCopy(msg, error) ?? consentRefusalCopy(msg, error)
    ?? maintenanceCopy(msg, error) ?? msg('conv-arg-save-error');
}

/** Read the list again when something on it is gone, since it was hidden or removed. */
function useRefresh(slug: string) {
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries(reasonsQuery(slug));
  return {refresh, refreshIfGone: (error: Error) => {
    if (error instanceof ApiContractError && error.status === 404) void refresh();
  }};
}

/** Store what a tick or Done changed in the copy on screen. The list is not read again, so
 *  the reasons stay where they are while someone is going through them. */
function useStatementUpdate(slug: string, id: number) {
  const queryClient = useQueryClient();
  return (change: (card: Statement) => Statement) =>
    queryClient.setQueryData(reasonsQuery(slug).queryKey, (current: Reasons | undefined) => {
      if (!current) return current;
      const featuredStatements = current.featuredStatements.map((card) => card.id === id ? change(card) : card);
      const completed = featuredStatements.filter((card) => card.complete).length;
      return {...current, featuredStatements, progress: {
        ...current.progress, completed, allDone: completed === featuredStatements.length,
      }};
    });
}

function ReasonRow({context: {data, csrfToken}, card, side, reason}: {
  context: Context; card: Statement; side: SideName; reason: Reason;
}) {
  const msg = useMessage();
  const {refresh, refreshIfGone} = useRefresh(data.slug);
  const update = useStatementUpdate(data.slug, card.id);
  const tick = useMutation({
    mutationFn: (selected: boolean) => putReasonTick(data.slug, reason.id, selected, csrfToken),
    onError: refreshIfGone,
    onSuccess: ({selected, statementComplete}) => update((current) => ({
      ...current, complete: statementComplete, sides: {...current.sides, [side]: {
        ...current.sides[side],
        reasons: current.sides[side].reasons.map((item) => item.id === reason.id ? {...item, selected} : item),
      }},
    })),
  });
  useClearedByConsent(tick.error, tick.reset);
  const moderate = useMutation({
    mutationFn: () => putAdminFeaturedArgument(data.conversationId, reason.id, {hidden: !reason.hidden}, csrfToken),
    onSuccess: refresh,
  });
  const checked = tick.isPending ? tick.variables : reason.selected;
  const error = tick.error ?? moderate.error;
  return <li className="at-card" data-picked={checked}>
    <div className="at-card-body">
      <label className="reason-tick">
        <input type="checkbox" checked={checked} disabled={!reason.capabilities.tick}
          onChange={(event) => { if (!tick.isPending) tick.mutate(event.target.checked); }} />
        <bdi className="at-card-text">{reason.body}</bdi>
      </label>
      <div className="at-card-meta">
        {reason.own && <span className="at-yours">{msg('conv-arg-yours')}</span>}
        {reason.hidden && <span className="at-hidden-badge">{msg('conv-arg-hidden')}</span>}
        {reason.capabilities.flag && <LegacyContentFlag slug={data.slug} target={{contentType: 'argument', targetId: reason.id}} csrfToken={csrfToken} />}
        {reason.capabilities.moderate && <button type="button" className={`btn-small${reason.hidden ? '' : ' btn-warn'}`}
          disabled={moderate.isPending} onClick={() => moderate.mutate()}>{reason.hidden ? msg('conv-arg-unhide') : msg('conv-arg-hide')}</button>}
      </div>
      {error && <p className="muted" role="alert">{errorCopy(msg, error)}</p>}
    </div>
  </li>;
}

function AddReason({context: {data, csrfToken}, card, side}: {context: Context; card: Statement; side: SideName}) {
  const msg = useMessage();
  const {refresh, refreshIfGone} = useRefresh(data.slug);
  const [open, setOpen] = useState(false);
  const [body, setBody] = useState('');
  const field = useRef<HTMLTextAreaElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const receipt = useRef<HTMLParagraphElement>(null);
  const added = useMutation({
    mutationFn: () => createArgument(data.slug, card.id, {side, body: body.trim()}, csrfToken),
    onError: refreshIfGone,
    onSuccess: async () => {
      await refresh();
      // The form is gone, so its focus moves to the line that replaced it.
      receipt.current?.focus();
    },
  });
  useClearedByConsent(added.error, added.reset);
  useEffect(() => { if (open) field.current?.focus(); }, [open]);
  const text = side === 'pro' ? {
    add: msg('conv-reasons-add-for'), guidance: msg('conv-arg-guidance-for'),
    placeholder: msg('conv-arg-placeholder-for', ARGUMENT_MAX_CHARACTERS),
  } : {
    add: msg('conv-reasons-add-against'), guidance: msg('conv-arg-guidance-against'),
    placeholder: msg('conv-arg-placeholder-against', ARGUMENT_MAX_CHARACTERS),
  };
  if (!card.sides[side].canAdd || added.isSuccess) {
    return <p className="at-col-note" ref={receipt} tabIndex={-1}>{msg('conv-reasons-added')}</p>;
  }
  if (!open) {
    return <button type="button" className="at-contribute at-contribute--idle reason-add" ref={opener}
      onClick={() => setOpen(true)}>{text.add}</button>;
  }
  // Text over the limit is kept as typed, never cut (#558); Add waits until it fits.
  const characters = countCharacters(body);
  const over = Math.max(0, characters - ARGUMENT_MAX_CHARACTERS);
  const fits = fitsLimit(body, ARGUMENT_MAX_CHARACTERS);
  const invalid = characters > 0 && !fits;
  const id = `reason-${card.id}-${side}`;
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (fits && !added.isPending) added.mutate();
  }
  function cancel() {
    setOpen(false);
    added.reset();
    globalThis.requestAnimationFrame(() => opener.current?.focus());
  }
  return <form className="contribute-composer" onSubmit={submit}>
    <div className="contribute-composer-header">
      <label className="contribute-composer-label" htmlFor={id}>{text.add}</label>
      {/* Here only: the page advises on writing, and its rules are those of the current version. */}
      <InternalLink className="contribute-help-link" href="/help/arguments" target="_blank" rel="noopener">{msg('conv-arg-tips')}<span className="sr-only">{' '}{msg('common-opens-in-new-tab')}</span></InternalLink>
      <span className="contribute-charcount" id={`${id}-count`}>{over > 0 ? msg('conv-composer-over-limit', over)
        : invalid ? msg('conv-composer-too-big') : `${characters} / ${ARGUMENT_MAX_CHARACTERS}`}</span>
    </div>
    <p className="contribute-guidance" id={`${id}-guidance`}>{text.guidance}</p>
    <textarea ref={field} id={id} className="contribute-textarea" rows={3} dir="auto" value={body} placeholder={text.placeholder}
      aria-describedby={`${id}-guidance${invalid ? ` ${id}-count` : ''}${added.error ? ` ${id}-error` : ''}`}
      aria-invalid={invalid || undefined} onChange={(event) => setBody(event.target.value)} />
    <div className="contribute-actions">
      <button type="button" className="btn-secondary" onClick={cancel}>{msg('common-cancel')}</button>
      <button type="submit" className="btn-primary" disabled={!fits || added.isPending}>{msg('conv-reasons-submit')}</button>
    </div>
    {added.error && <p className="muted" id={`${id}-error`} role="alert">{errorCopy(msg, added.error)}</p>}
  </form>;
}

function ReasonColumn({context, card, side}: {context: Context; card: Statement; side: SideName}) {
  const msg = useMessage();
  const {reasons, canAdd} = card.sides[side];
  return <ArgumentColumn side={side}>
    {reasons.length > 0 && <fieldset className="reason-list">
      {/* The question is asked once on screen; a screen reader hears it with each side. */}
      <legend className="sr-only">{msg('conv-reasons-question')} {side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</legend>
      <ul>{reasons.map((reason) => <ReasonRow key={reason.id} context={context} card={card} side={side} reason={reason} />)}</ul>
    </fieldset>}
    {reasons.length === 0 && canAdd && <p className="at-col-note">{side === 'pro' ? msg('conv-reasons-empty-for') : msg('conv-reasons-empty-against')}</p>}
    <AddReason context={context} card={card} side={side} />
  </ArgumentColumn>;
}

function StatementPanel({context, card, index, current, go}: {
  context: Context; card: Statement; index: number; current: boolean; go: (index: number, control?: string) => void;
}) {
  const msg = useMessage();
  const {data, csrfToken} = context;
  const statements = data.featuredStatements;
  const update = useStatementUpdate(data.slug, card.id);
  const {refreshIfGone} = useRefresh(data.slug);
  const status = useRef<HTMLParagraphElement>(null);
  const done = useMutation({
    mutationFn: () => putReasonsDone(data.slug, card.id, csrfToken),
    onError: refreshIfGone,
    onSuccess: () => {
      update((value) => ({...value, complete: true}));
      // On to the next open statement, or to the line that says everything is done.
      const order = [...statements.keys()].map((step) => (index + 1 + step) % statements.length);
      const next = order.find((position) => position !== index && !statements[position]!.complete);
      if (next === undefined) status.current?.focus();
      else go(next);
    },
  });
  useClearedByConsent(done.error, done.reset);
  return <ArgumentPanel text={card.statement.text} id={`fs-${card.id}`} tabIndex={-1}
    className={current ? '' : 'arg-block--hidden'} aria-hidden={!current || undefined}
    flag={<LegacyContentFlag slug={data.slug} target={{contentType: 'statement', targetId: card.statement.id}} csrfToken={csrfToken} corner />}
    steps={<div className="reasons-question">
      <p><strong>{msg('conv-reasons-question')}</strong></p>
      <p className="muted">{msg('conv-reasons-help')}</p>
    </div>}
    pro={<ReasonColumn context={context} card={card} side="pro" />}
    con={<ReasonColumn context={context} card={card} side="con" />}>
    <div className="reasons-done">
      {!card.complete && <button type="button" className="btn-primary" disabled={done.isPending}
        onClick={() => done.mutate()}>{msg('conv-reasons-done')}</button>}
      <p role="status" ref={status} tabIndex={-1}>{data.progress.allDone
        ? <><strong>{msg('conv-arg-complete-title')}</strong> {msg('conv-reasons-complete')}</>
        : card.complete && msg('conv-reasons-statement-done')}</p>
      {done.error && <p className="muted" role="alert">{errorCopy(msg, done.error)}</p>}
    </div>
    <div className="at-nav">
      <button className="at-navbtn at-navbtn--prev" type="button" disabled={index === 0} aria-label={msg('conv-nav-prev-aria')} onClick={() => go(index - 1, '.at-navbtn--prev:not(:disabled)')}><span className="dir-glyph" aria-hidden="true">←</span> {msg('conv-nav-prev')}</button>
      <div className="at-circles" role="group" aria-label={msg('conv-arg-progress-aria')}>{statements.map((item, position) => <Circle key={item.id}
        state={item.complete ? 'complete' : 'none'} number={position + 1} current={position === index}
        label={item.complete ? msg('conv-circle-aria-complete', position + 1) : msg('conv-reasons-circle-open', position + 1)}
        onClick={() => go(position, `.at-circle:nth-of-type(${position + 1})`)} />)}</div>
      <button className="at-navbtn at-navbtn--next" type="button" disabled={index === statements.length - 1} aria-label={msg('conv-nav-next-aria')} onClick={() => go(index + 1, '.at-navbtn--next:not(:disabled)')}>{msg('conv-nav-next')} <span className="dir-glyph" aria-hidden="true">→</span></button>
    </div>
    <p className="at-circles-legend">{msg('conv-reasons-circle-legend')}</p>
  </ArgumentPanel>;
}

/** The Arguments beta (#400): every reason is visible at once, people tick any number of
 *  them, and adding one is optional. The server sends an order and no counts. */
export function ReasonsPanel({slug, csrfToken}: {slug: string; csrfToken: string}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(reasonsQuery(slug));
  const [currentId, setCurrentId] = useState(() => {
    const match = globalThis.location.hash.match(/^#fs-(\d+)$/);
    return match ? Number(match[1]) : data.progress.currentFeaturedStatementId;
  });
  const statements = data.featuredStatements;
  const index = Math.max(0, statements.findIndex((card) => card.id === currentId));
  // Each panel draws its own navigation, so the focus follows to the panel now shown (#461).
  function go(target: number, control?: string) {
    const id = statements[target]!.id;
    setCurrentId(id);
    globalThis.requestAnimationFrame(() => {
      const panel = document.getElementById(`fs-${id}`);
      ((control && panel?.querySelector<HTMLElement>(control)) || panel)?.focus();
    });
  }
  if (statements.length === 0) return <div className="landing-section"><p className="muted">{msg('conv-arg-none')}</p></div>;
  return <div className="arg-panels">{statements.map((card, position) => <StatementPanel key={card.id}
    context={{data, csrfToken}} card={card} index={position} current={position === index} go={go} />)}</div>;
}
