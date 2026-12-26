import {useEffect, useRef, useState, type FormEvent, type MouseEvent} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {
  argumentMappingQuery,
  createArgument,
  putAdminFeaturedArgument,
  putArgumentPriority,
  skipArgumentContribution,
} from '../../api/queries';
import {LegacyContentFlag} from './legacy-content-flag';
import {consentRefusalCopy, useClearedByConsent} from './practice-consent';
import {accessLostRefusalCopy} from './access-lost';
import {InternalLink} from '../../internal-link';
import {useMessage, type Message} from '../../i18n/messages';
import {richHtml} from '../../i18n/rich-html';
import {maintenanceCopy} from '../../maintenance';
import {countCharacters, fitsLimit} from '../../text-rules';

type Mapping = components['schemas']['ArgumentMapping'];
type Featured = components['schemas']['ArgumentFeaturedStatement'];
type Side = components['schemas']['ArgumentSide'];
type ArgumentItem = components['schemas']['ArgumentItem'];
type SideName = 'pro' | 'con';

/** The most characters an argument may have; the server refuses a longer one. */
export const ARGUMENT_MAX_CHARACTERS = 280;

const sideCopy = {
  pro: {sign: '+', className: 'for'},
  con: {sign: '−', className: 'against'},
} as const;

/** Each side's copy is its own message rather than one message with the side interpolated:
 *  "for-argument" and "against-argument" inflect differently in many languages. Written out
 *  per side so the key-existence guard can see every key. */
function sideMessages(msg: Message, side: SideName) {
  return side === 'pro' ? {
    add: msg('conv-arg-add-for'),
    composerLabel: msg('conv-arg-composer-label-for'),
    guidance: msg('conv-arg-guidance-for'),
    placeholder: msg('conv-arg-placeholder-for', ARGUMENT_MAX_CHARACTERS),
    added: msg('conv-arg-added-for'),
  } : {
    add: msg('conv-arg-add-against'),
    composerLabel: msg('conv-arg-composer-label-against'),
    guidance: msg('conv-arg-guidance-against'),
    placeholder: msg('conv-arg-placeholder-against', ARGUMENT_MAX_CHARACTERS),
    added: msg('conv-arg-added-against'),
  };
}

function Contribution({slug, csrfToken, featuredId, side, value}: {
  slug: string;
  csrfToken: string;
  featuredId: number;
  side: SideName;
  value: Side['contribution'];
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [state, setState] = useState<'idle' | 'composing' | 'submitted' | 'skipped'>(
    value.status === 'pending' ? 'idle' : value.status,
  );
  const [body, setBody] = useState('');
  // Text over the limit is kept as typed, never cut (#558); Submit waits until it fits.
  const characters = countCharacters(body);
  const overLimit = Math.max(0, characters - ARGUMENT_MAX_CHARACTERS);
  // Within 280 but over the hidden storage caps (long emoji sequences): the server refuses it.
  const fits = fitsLimit(body, ARGUMENT_MAX_CHARACTERS);
  const tooBig = !fits && overLimit === 0 && characters > 0;
  const invalid = overLimit > 0 || tooBig;
  const countId = `contribute-count-${featuredId}-${side}`;
  const guidanceId = `contribute-guidance-${featuredId}-${side}`;
  const errorId = `contribute-error-${featuredId}-${side}`;
  const copy = sideCopy[side];
  const text = sideMessages(msg, side);
  useEffect(() => {
    if (value.status !== 'pending') setState(value.status);
  }, [value.status]);
  const refresh = () => queryClient.invalidateQueries(argumentMappingQuery(slug));
  function refreshIfRemoved(error: Error) {
    if (error instanceof ApiContractError && error.code === 'not_found') void refresh();
  }
  const submit = useMutation({
    onError: refreshIfRemoved,
    mutationFn: () => createArgument(
      slug, featuredId, {side, body: body.trim()}, csrfToken,
    ),
    // Only the latest attempt's refusal is shown: an older skip error would be stale.
    onMutate: (): void => skip.reset(),
    onSuccess: async () => {
      setState('submitted');
      await refresh();
    },
  });
  const skip = useMutation({
    onError: refreshIfRemoved,
    mutationFn: () => skipArgumentContribution(slug, featuredId, side, csrfToken),
    onMutate: (): void => submit.reset(),
    onSuccess: async () => {
      setState('skipped');
      await refresh();
    },
  });
  useClearedByConsent(submit.error, submit.reset);
  useClearedByConsent(skip.error, skip.reset);

  function compose() {
    setState('composing');
    queueMicrotask(() => textareaRef.current?.focus());
  }

  function submitForm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (fits) submit.mutate();
  }

  return (
    <div className="contribute-wrapper" data-state={state} data-side={side} data-fs={featuredId}>
      <button className="at-contribute at-contribute--idle contribute-affordance" type="button" onClick={compose}>
        <span className="at-contribute-glyph" style={{background: side === 'pro' ? 'color-mix(in srgb, var(--agree) 12%, transparent)' : 'color-mix(in srgb, var(--disagree) 12%, transparent)', color: side === 'pro' ? 'var(--agree)' : 'var(--disagree)', fontWeight: 700}} aria-hidden="true">{copy.sign}</span>
        {text.add}
      </button>
      <button className="at-direct-skip contribute-direct-skip" type="button" disabled={skip.isPending} onClick={() => skip.mutate()}>{msg('conv-arg-nothing')}</button>
      <form className="contribute-composer" onSubmit={submitForm}>
        <div className="contribute-composer-header">
          <span className="contribute-glyph filled">{copy.sign}</span>
          <span className="contribute-composer-label" id={`contribute-label-${featuredId}-${side}`}>{text.composerLabel}</span>
          <InternalLink className="contribute-help-link" href="/help/arguments" target="_blank" rel="noopener">{msg('conv-arg-tips')}<span className="sr-only">{' '}{msg('common-opens-in-new-tab')}</span></InternalLink>
          <span className="contribute-charcount" id={countId}>{overLimit > 0 ? msg('conv-composer-over-limit', overLimit) : tooBig ? msg('conv-composer-too-big') : <><span className="cc-len">{characters}</span> / {ARGUMENT_MAX_CHARACTERS}</>}</span>
        </div>
        <p className="contribute-guidance" id={guidanceId}>{text.guidance}</p>
        <textarea ref={textareaRef} className="contribute-textarea" rows={3} aria-labelledby={`contribute-label-${featuredId}-${side}`} aria-describedby={[guidanceId, invalid && countId, (submit.error || skip.error) && errorId].filter(Boolean).join(' ')} aria-invalid={invalid || undefined} placeholder={text.placeholder} value={body} onChange={(event) => setBody(event.target.value)} />
        <div className="contribute-actions">
          <button type="button" className="btn-secondary contribute-skip-btn" disabled={skip.isPending} onClick={() => skip.mutate()}>{msg('conv-arg-nothing')}</button>
          <button type="submit" className="btn-primary contribute-submit-btn" disabled={!fits || submit.isPending}>{msg('conv-arg-submit')}</button>
        </div>
      </form>
      <div className={`at-contribute at-contribute--done contribute-submitted contribute-submitted--${side}`}>
        <span className="at-contribute-glyph"><svg width="11" height="9" viewBox="0 0 13 10" fill="none" aria-hidden="true"><path d="M1 5L4.5 8.5L12 1" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg></span>
        {text.added}
      </div>
      <div className="at-contribute at-contribute--skipped contribute-skipped">
        <span className="at-contribute-glyph" aria-hidden="true">↷</span>
        {msg('conv-arg-skipped')}
        <button type="button" className="at-link contribute-changemind" onClick={compose}>{msg('conv-arg-changemind')}</button>
      </div>
      {(submit.error || skip.error) && <p className="muted" id={errorId} role="alert">{accessLostRefusalCopy(msg, submit.error ?? skip.error) ?? consentRefusalCopy(msg, submit.error ?? skip.error) ?? maintenanceCopy(msg, submit.error ?? skip.error) ?? msg('conv-arg-save-error')}</p>}
    </div>
  );
}

function PickMark() {
  return <svg width="10" height="8" viewBox="0 0 10 8" fill="none" aria-hidden="true"><path d="M1 4L3.5 6.5L9 1" stroke="white" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

function ArgumentCard({mapping, slug, csrfToken, side, item, prioritization}: {
  mapping: Mapping;
  slug: string;
  csrfToken: string;
  side: SideName;
  item: ArgumentItem;
  prioritization: Side['prioritization'];
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState(item.selected);
  const [importance, setImportance] = useState(item.importanceVoteCount);
  useEffect(() => {
    setSelected(item.selected);
    setImportance(item.importanceVoteCount);
  }, [item.importanceVoteCount, item.selected]);
  const priority = useMutation({
    mutationFn: (next: boolean) => putArgumentPriority(slug, item.id, next, csrfToken),
    onMutate: (next) => {
      setSelected(next);
      setImportance((count) => Math.max(0, count + (next ? 1 : -1)));
    },
    onError: (error, next) => {
      if (error instanceof ApiContractError && error.code === 'not_found') {
        void queryClient.invalidateQueries(argumentMappingQuery(slug));
      }
      setSelected(!next);
      setImportance((count) => Math.max(0, count + (next ? -1 : 1)));
    },
    onSuccess: () => queryClient.invalidateQueries(argumentMappingQuery(slug)),
  });
  useClearedByConsent(priority.error, priority.reset);
  const priorityError = accessLostRefusalCopy(msg, priority.error) ?? consentRefusalCopy(msg, priority.error) ?? maintenanceCopy(msg, priority.error);
  const moderate = useMutation({
    mutationFn: () => putAdminFeaturedArgument(
      mapping.conversationId, item.id, {hidden: !item.hidden}, csrfToken,
    ),
    onSuccess: () => queryClient.invalidateQueries(argumentMappingQuery(slug)),
  });
  const limitReached = item.capabilities.prioritize
    && prioritization.selectedCount >= prioritization.selectionBudget
    && !selected;
  const volumeLocked = !item.hidden
    && !item.capabilities.prioritize
    && prioritization.argumentCount < prioritization.requiredArgumentCount;

  function toggle(event: MouseEvent<HTMLElement>) {
    if ((event.target as HTMLElement).closest('form, .btn-small, .content-flag')) return;
    if (!item.capabilities.prioritize || limitReached || priority.isPending) return;
    priority.mutate(!selected);
  }

  return (
    <div className="at-card argument-card" data-side={side} data-arg-id={item.id} data-picked={selected} data-own={item.own} data-can-vote={item.capabilities.prioritize} data-limit-reached={limitReached} data-hidden={item.hidden} onClick={toggle}>
      <button className="at-pick argument-checkbox" type="button" aria-pressed={selected} aria-label={msg('conv-arg-mark')} aria-hidden={item.hidden || undefined} aria-disabled={volumeLocked || undefined} tabIndex={item.hidden ? -1 : item.capabilities.prioritize || volumeLocked ? 0 : -1}>
        {selected && <PickMark />}
      </button>
      <div className="at-card-body argument-body">
        <p className="at-card-text argument-text">{item.body}</p>
        <div className="at-card-meta argument-meta">
          <span className="at-star argument-importance">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>
            <strong className="importance-count" aria-hidden="true">{importance}</strong><span className="sr-only">{msg('conv-arg-importance-votes', importance)}</span>
          </span>
          {item.own && <span className="at-yours argument-yours">{msg('conv-arg-yours')}</span>}
          {item.hidden && <span className="at-hidden-badge argument-hidden-badge">{msg('conv-arg-hidden')}</span>}
          {item.capabilities.flag && <LegacyContentFlag slug={slug} target={{contentType: 'argument', targetId: item.id}} csrfToken={csrfToken} />}
          {item.capabilities.moderate && <span style={{display: 'inline-flex', gap: 4, marginLeft: 'auto'}}><button type="button" className={`btn-small${item.hidden ? '' : ' btn-warn'}`} disabled={moderate.isPending} onClick={(event) => { event.stopPropagation(); moderate.mutate(); }}>{item.hidden ? msg('conv-arg-unhide') : msg('conv-arg-hide')}</button></span>}
        </div>
        {/* A refused mark is reverted; during maintenance (#619) say why, so it does not look ignored. */}
        {priorityError && <p className="muted" role="alert">{priorityError}</p>}
      </div>
    </div>
  );
}

function ArgumentColumn({mapping, slug, csrfToken, card, side}: {
  mapping: Mapping;
  slug: string;
  csrfToken: string;
  card: Featured;
  side: SideName;
}) {
  const msg = useMessage();
  const value = card.sides[side];
  const copy = sideCopy[side];
  const gate = value.contribution.status !== 'pending';
  const voteReady = value.prioritization.available;
  return (
    <div className={`at-col at-col--${copy.className}`}>
      <div className="at-col-head"><span className="at-col-sign" aria-hidden="true">{copy.sign}</span><span className="at-col-label">{side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</span><span className="at-col-count">{value.arguments.length}</span></div>
      <Contribution slug={slug} csrfToken={csrfToken} featuredId={card.id} side={side} value={value.contribution} />
      {!gate && value.arguments.length === 0 && <p className="at-col-note">{msg('conv-arg-locked-note')}</p>}
      {value.arguments.map((item) => <ArgumentCard key={item.id} mapping={mapping} slug={slug} csrfToken={csrfToken} side={side} item={item} prioritization={value.prioritization} />)}
      {card.contributionsComplete && !voteReady && <div className="at-volnote" id={`volnote-${side}-${card.id}`}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 9v4M12 17h.01" /><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" /></svg><span>{side === 'pro'
        ? msg('conv-arg-volnote-for', value.prioritization.selectionBudget, value.arguments.length)
        : msg('conv-arg-volnote-against', value.prioritization.selectionBudget, value.arguments.length)}</span></div>}
    </div>
  );
}

function Circle({state, number, current, onClick}: {state: 'none' | 'half' | 'complete'; number: number; current: boolean; onClick: () => void}) {
  const msg = useMessage();
  // A whole message per state: the state word agrees with "statement" in many languages.
  const label = state === 'complete' ? msg('conv-circle-aria-complete', number)
    : state === 'half' ? msg('conv-circle-aria-in-progress', number)
      : msg('conv-circle-aria-not-started', number);
  return (
    <button className="at-circle" type="button" aria-label={label} aria-current={current ? 'step' : undefined} onClick={onClick}>
      <svg viewBox="0 0 36 36" aria-hidden="true" focusable="false">
        <circle cx="18" cy="18" r="15" fill={state === 'complete' ? 'var(--spot)' : 'var(--surface)'} stroke={current ? 'var(--ink)' : state === 'none' ? 'var(--muted)' : 'var(--pass)'} strokeWidth={current ? 3 : 2} />
        {state === 'half' && <path d="M18 3 A15 15 0 0 0 18 33 Z" fill="var(--spot)" />}
        {/* White on the spot fill; on the half fill the number straddles the spot colour and white, so it is dark with a white halo. */}
        <text x="18" y="22" textAnchor="middle" className="at-circle-label" fill={state === 'complete' ? 'var(--surface)' : state === 'half' ? 'var(--ink)' : 'var(--pass)'} stroke={state === 'half' ? 'var(--surface)' : undefined} strokeWidth={state === 'half' ? 3 : undefined} paintOrder="stroke">{number}</text>
      </svg>
    </button>
  );
}

function panelState(card: Featured): 'none' | 'half' | 'complete' {
  return card.complete ? 'complete' : card.contributionsComplete ? 'half' : 'none';
}

function FeaturedPanel({mapping, slug, csrfToken, card, index, currentIndex, setIndex}: {
  mapping: Mapping;
  slug: string;
  csrfToken: string;
  card: Featured;
  index: number;
  currentIndex: number;
  setIndex: (index: number) => void;
}) {
  const msg = useMessage();
  const [expanded, setExpanded] = useState(false);
  const complete = mapping.progress.allDone;
  const pro = card.sides.pro.prioritization;
  const con = card.sides.con.prioritization;
  const sideDone = (sideName: SideName) => card.contributionsComplete || card.sides[sideName].contribution.status !== 'pending';
  // One message per combination, so the marks and separator stay inside translatable text.
  // Each panel draws its own navigation, so switching hides the panel that holds the
  // pressed control and focus would drop to the page body (#461). Move it to the same
  // control in the panel now shown, or to that panel itself when the control is disabled.
  function go(target: number, control: 'circle' | 'prev' | 'next') {
    setIndex(target);
    globalThis.requestAnimationFrame(() => {
      const next = mapping.featuredStatements[target];
      const panel = next ? document.getElementById(`fs-${next.id}`) : null;
      const selector = control === 'circle' ? `.at-circle:nth-of-type(${target + 1})` : `.at-navbtn--${control}:not(:disabled)`;
      (panel?.querySelector<HTMLElement>(selector) ?? panel)?.focus();
    });
  }
  // Each side's status in words, "done" or "to do" (#255), rather than a ✓ whose absence
  // had to be read as "not yet".
  const stepOneSub = sideDone('pro')
    ? (sideDone('con') ? msg('conv-arg-step1-status-both') : msg('conv-arg-step1-status-for'))
    : (sideDone('con') ? msg('conv-arg-step1-status-against') : msg('conv-arg-step1-status-none'));
  return (
    <div className={`at-panel arg-block${index !== currentIndex ? ' arg-block--hidden' : ''}${complete ? ' at-panel--done' : ''}${expanded ? ' at-panel--expanded' : ''}`} id={`fs-${card.id}`} tabIndex={-1} data-index={index} aria-hidden={index !== currentIndex || undefined}>
      <div className="at-head" {...(complete ? {role: 'button', tabIndex: 0, 'aria-expanded': expanded, 'aria-label': expanded ? msg('conv-arg-panel-collapse-aria') : msg('conv-arg-panel-expand-aria'), onClick: () => setExpanded(!expanded)} : {})}>
        <div className="at-head-main">
          <LegacyContentFlag slug={slug} target={{contentType: 'statement', targetId: card.statement.id}} csrfToken={csrfToken} corner />
          <div className="at-featured-label" aria-hidden="true"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="m12 2 3 7 7 .5-5.5 4.5 2 7-6.5-4-6.5 4 2-7L2 9.5 9 9z" /></svg>{msg('conv-arg-featured-label')}</div>
          <p className="at-stmt">{card.statement.text}</p>
        </div>
        <div className="at-steps" id={`steps-${card.id}`}>
          <div className={`at-step ${card.contributionsComplete ? 'at-step--done' : 'at-step--active'}`} id={`step1-${card.id}`}><span className="at-step-num">1</span><div><div className="at-step-name">{msg('conv-arg-step1-name')}</div><div className="at-step-sub" id={`step1-sub-${card.id}`}>{stepOneSub}</div></div></div>
          <div className={`at-step ${card.contributionsComplete ? 'at-step--active' : 'at-step--locked'}`} id={`step2-${card.id}`}><span className="at-step-num">2</span><div><div className="at-step-name">{msg('conv-arg-step2-name')}</div><div className="at-step-sub" id={`step2-sub-${card.id}`}>{card.contributionsComplete ? msg('conv-arg-step2-sub', pro.selectedCount, pro.selectionBudget, con.selectedCount, con.selectionBudget) : msg('conv-arg-step2-locked')}</div></div></div>
        </div>
        <span className="at-collapse-chevron" aria-hidden="true" hidden={!complete}>{expanded ? '▲' : '▼'}</span>
      </div>
      <div className="at-cols"><ArgumentColumn mapping={mapping} slug={slug} csrfToken={csrfToken} card={card} side="pro" /><div className="at-rule" aria-hidden="true" /><ArgumentColumn mapping={mapping} slug={slug} csrfToken={csrfToken} card={card} side="con" /></div>
      <div className="at-nav">
        <button className="at-navbtn at-navbtn--prev" type="button" disabled={index === 0} aria-label={msg('conv-nav-prev-aria')} onClick={() => go(index - 1, 'prev')}><span className="dir-glyph" aria-hidden="true">←</span> {msg('conv-nav-prev')}</button>
        <div className="at-circles" role="group" aria-label={msg('conv-arg-progress-aria')}>{mapping.featuredStatements.map((item, circleIndex) => <Circle key={item.id} state={panelState(item)} number={circleIndex + 1} current={circleIndex === index} onClick={() => go(circleIndex, 'circle')} />)}</div>
        <button className="at-navbtn at-navbtn--next" type="button" disabled={index === mapping.featuredStatements.length - 1} aria-label={msg('conv-nav-next-aria')} onClick={() => go(index + 1, 'next')}>{msg('conv-nav-next')} <span className="dir-glyph" aria-hidden="true">→</span></button>
      </div>
      <p className="at-circles-legend">{msg('conv-circle-legend')}</p>
    </div>
  );
}

export function LegacyArgumentMappingPanel({slug, csrfToken}: {slug: string; csrfToken: string}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(argumentMappingQuery(slug));
  const [collapsed, setCollapsed] = useState(false);
  // A refresh can remove the current card or any card before it (#786).
  const [currentId, setCurrentId] = useState(() => {
    const match = globalThis.location.hash.match(/^#fs-(\d+)$/);
    return match ? Number(match[1]) : data.featuredStatements[0]?.id;
  });
  const index = Math.max(0, data.featuredStatements.findIndex((item) => item.id === currentId));
  function setIndex(position: number) {
    setCurrentId(data.featuredStatements[position]?.id);
  }
  useEffect(() => {
    try {
      setCollapsed(globalThis.localStorage.getItem(`at-orient-${slug}`) === 'collapsed');
    } catch { /* storage can be unavailable without changing the default */ }
  }, [slug]);
  function toggleOrientation() {
    const next = !collapsed;
    setCollapsed(next);
    try { globalThis.localStorage.setItem(`at-orient-${slug}`, next ? 'collapsed' : 'open'); } catch { /* presentation still updates */ }
  }
  if (data.featuredStatements.length === 0) return <div className="landing-section"><p className="muted">{msg('conv-arg-none')}</p></div>;
  return (
    <>
      <p className="sr-only" id="arg-alert" role="alert" />
      <div className={`at-orient${collapsed ? ' at-collapsed' : ''}`} id={`at-orient-${slug}`}>
        <span className="at-orient-icon" aria-hidden="true">?</span>
        <div className="at-orient-body" id={`at-orient-body-${slug}`}>
          <div className="at-orient-full" dangerouslySetInnerHTML={richHtml(msg('conv-orient-full'))} />
          <div className="at-orient-full" dangerouslySetInnerHTML={richHtml(msg('conv-orient-then'))} />
          <div className="at-orient-mini" dangerouslySetInnerHTML={richHtml(msg('conv-orient-mini'))} />
        </div>
        <button className="at-orient-toggle" type="button" aria-expanded={!collapsed} aria-controls={`at-orient-body-${slug}`} onClick={toggleOrientation}>{collapsed ? <>{msg('conv-orient-whatis')} <span aria-hidden="true">▼</span></> : <>{msg('conv-orient-collapse')} <span aria-hidden="true">▲</span></>}</button>
      </div>
      <div className="at-complete" id="at-complete" hidden={!data.progress.allDone}><div className="interlude"><span className="interlude-glyph"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg></span><h2 className="interlude-title">{msg('conv-arg-complete-title')}</h2><p className="interlude-sub">{msg('conv-arg-complete-sub')}</p></div></div>
      <div className="arg-panels">{data.featuredStatements.map((card, cardIndex) => <FeaturedPanel key={card.id} mapping={data} slug={slug} csrfToken={csrfToken} card={card} index={cardIndex} currentIndex={index} setIndex={setIndex} />)}</div>
    </>
  );
}
