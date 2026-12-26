import {useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties} from 'react';
import {useMutation} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {createContentFlag} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {flagCategoryLabels} from '../../i18n/server-labels';
import {maintenanceCopy} from '../../maintenance';
import {consentRefusalCopy, useClearedByConsent} from './practice-consent';
import {accessLostRefusalCopy} from './access-lost';

type FlagRequest = components['schemas']['CreateContentFlagRequest'];
type ContentType = FlagRequest['contentType'];

// Matches the panel's width in static/style.css (.content-flag form, .content-flag-thanks).
const PANEL_WIDTH = 220;
const EDGE_GAP = 8;
// Narrower than this, the reason picker and the Send button no longer fit.
const MIN_PANEL_WIDTH = 160;

type Bounds = {left: number; right: number};

// The edges the panel must stay inside: the screen, and the inner box of every ancestor
// that clips its overflow (the arguments tab's panel does). At phone width that panel can be
// wider than the screen, so neither alone is enough (#254).
function clipBounds(from: HTMLElement): Bounds {
  const bounds = {left: 0, right: document.documentElement.clientWidth || window.innerWidth};
  for (let el = from.parentElement; el; el = el.parentElement) {
    if (getComputedStyle(el).overflowX === 'visible') continue;
    const rect = el.getBoundingClientRect();
    // Leave out the borders and a scrollbar: the panel cannot use them.
    bounds.left = Math.max(bounds.left, rect.left + el.clientLeft);
    bounds.right = Math.min(bounds.right, rect.right - (el.offsetWidth - el.clientWidth - el.clientLeft));
  }
  return bounds;
}

export type FlagPanelPlacement = {opensRight: boolean; width?: number};

// The panel opens leftward from the trigger. A trigger near the left of its card (an
// argument's flag) would push it past the card's edge, where it is cut off (#254): open
// toward the side with more room, and narrow the panel when neither side has its width.
// Measured on the trigger, so it works in either text direction.
export function placeFlagPanel(trigger: Bounds, bounds: Bounds): FlagPanelPlacement {
  const roomLeftward = trigger.right - bounds.left;
  const roomRightward = bounds.right - trigger.left;
  if (roomLeftward >= PANEL_WIDTH) return {opensRight: false};
  const opensRight = roomRightward > roomLeftward;
  const room = opensRight ? roomRightward : roomLeftward;
  return room >= PANEL_WIDTH
    ? {opensRight}
    : {opensRight, width: Math.max(room - EDGE_GAP, MIN_PANEL_WIDTH)};
}

export function useContentFlag(slug: string, csrfToken: string) {
  const msg = useMessage();
  const mutation = useMutation({
    gcTime: 0,
    mutationFn: (flag: FlagRequest) => createContentFlag(slug, flag, csrfToken),
  });
  useClearedByConsent(mutation.error, mutation.reset);
  const refusal = mutation.error && (accessLostRefusalCopy(msg, mutation.error)
    ?? consentRefusalCopy(msg, mutation.error) ?? maintenanceCopy(msg, mutation.error)
    ?? msg('conv-flag-failed'));
  return {mutation, refusal};
}

type FlagProps = {
  slug: string;
  target: Pick<FlagRequest, 'contentType' | 'targetId'>;
  csrfToken: string;
  corner?: boolean;
};

export function LegacyContentFlag(props: FlagProps) {
  // A new target must never inherit a draft or a receipt from the previous card.
  const {slug, target} = props;
  return <FlagForm key={[slug, target.contentType, target.targetId].join(':')} {...props} />;
}

function FlagForm({slug, target, csrfToken, corner = false}: FlagProps) {
  const msg = useMessage();
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const triggerRef = useRef<HTMLElement>(null);
  const fieldId = useId().replaceAll(':', '');
  const [category, setCategory] = useState<FlagRequest['category']>('personal_attack');
  const [detail, setDetail] = useState('');
  const [open, setOpen] = useState(false);
  // The label also shows as a tooltip on keyboard focus and on a tap, where `title` never
  // shows (#254). After a tap it fades on its own.
  const [tip, setTip] = useState<'focus' | 'tap' | null>(null);
  useEffect(() => {
    if (tip !== 'tap') return;
    const timeout = globalThis.setTimeout(() => setTip(null), 1500);
    return () => globalThis.clearTimeout(timeout);
  }, [tip]);
  const [place, setPlace] = useState<FlagPanelPlacement>({opensRight: false});
  useLayoutEffect(() => {
    const details = detailsRef.current;
    setPlace((open || tip) && details
      ? placeFlagPanel(details.getBoundingClientRect(), clipBounds(details))
      : {opensRight: false});
  }, [open, tip]);
  // Keyed by every content type, so a new one fails to compile until it has its own label.
  const triggerLabel: Record<ContentType, string> = {
    statement: msg('conv-flag-aria-statement'),
    argument: msg('conv-flag-aria-argument'),
  };
  const {mutation, refusal} = useContentFlag(slug, csrfToken);
  useEffect(() => {
    if (!mutation.data) return;
    // The form just hid under the focus: put it back on the trigger, which stays.
    const active = document.activeElement;
    if (!active || active === document.body || detailsRef.current?.contains(active)) triggerRef.current?.focus();
    const timeout = globalThis.setTimeout(() => {
      if (detailsRef.current) detailsRef.current.open = false;
      setDetail('');
      mutation.reset();
    }, 2200);
    return () => globalThis.clearTimeout(timeout);
  }, [mutation.data, mutation.reset]);
  return (
    <details ref={detailsRef} className={`content-flag${corner ? ' content-flag--corner' : ''}${place.opensRight ? ' content-flag--opens-right' : ''}`} style={place.width === undefined ? undefined : {'--content-flag-width': `${place.width}px`} as CSSProperties} onToggle={(event) => setOpen(event.currentTarget.open)} onKeyDown={(event) => {
      if (event.key !== 'Escape') return;
      // With the panel closed, Escape still dismisses the keyboard-focus tooltip without
      // moving focus (WCAG 1.4.13: content shown on focus can be dismissed).
      if (!event.currentTarget.open) {
        setTip(null);
        return;
      }
      event.currentTarget.open = false;
      triggerRef.current?.focus();
    }}>
      <summary ref={triggerRef} className={`content-flag-trigger${tip ? ' content-flag-trigger--tip' : ''}`} aria-label={triggerLabel[target.contentType]} title={triggerLabel[target.contentType]}
        onPointerDown={(event) => { if (event.pointerType !== 'mouse') setTip('tap'); }}
        onFocus={(event) => { if (event.currentTarget.matches(':focus-visible')) setTip('focus'); }}
        onBlur={() => setTip((current) => current === 'focus' ? null : current)}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 21V4a1 1 0 0 1 1-1h11.5a1 1 0 0 1 .8 1.6L14 9l3.3 4.4a1 1 0 0 1-.8 1.6H5" /></svg>
      </summary>
      <form hidden={Boolean(mutation.data)} onSubmit={event => {
        event.preventDefault();
        mutation.mutate({...target, category, ...(detail.trim() ? {detail: detail.trim()} : {})});
      }}>
        <label className="sr-only" htmlFor={`${fieldId}-category`}>{msg('conv-flag-reason-label')}</label>
        <select id={`${fieldId}-category`} name="category" required value={category} onChange={(event) => setCategory(event.target.value as typeof category)}>
          {Object.entries(flagCategoryLabels(msg)).map(([key, label]) =>
            key === 'unclear' && target.contentType !== 'statement'
              ? null : <option key={key} value={key}>{label}</option>)}
        </select>
        <label className="sr-only" htmlFor={`${fieldId}-detail`}>{msg('conv-flag-details-label')}</label>
        <textarea id={`${fieldId}-detail`} name="detail" rows={2} maxLength={1000} required={category === 'other'} placeholder={category === 'other' ? msg('conv-flag-details-required-placeholder') : msg('conv-flag-details-placeholder')} value={detail} onChange={(event) => setDetail(event.target.value)} />
        <button type="submit" className="btn-small" disabled={mutation.isPending}>{msg('conv-flag-send')}</button>
      </form>
      {/* Maintenance mode (#619): the flag was not sent; say why rather than nothing. */}
      {refusal && <p className="error" role="alert">{refusal}</p>}
      {/* Always present, so screen readers announce the thanks when it is filled in (#254). */}
      <p className={mutation.data ? 'content-flag-thanks' : 'sr-only'} role="status">{mutation.data ? msg('conv-flag-thanks') : null}</p>
    </details>
  );
}
