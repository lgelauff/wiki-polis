import {useEffect, useRef, useState, type CSSProperties} from 'react';

import {useMessage} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';
import {clipBounds, placeTip, type TipPlacement} from './tip-placement';

/** The phases with a symbol (#720). The other route phases (featured selection, clean-up)
 *  are the organizers' steps and have none. */
export const PHASE_SYMBOL: Record<string, string> = {
  submission: 'explore', argument_mapping: 'arguments', informed_voting: 'informed-vote', public_results: 'report',
};

/** The symbol as decoration beside its phase's written name, and the only form allowed
 *  inside a tab, a button or a link, where nothing else may be focusable (#727). Nothing
 *  for a phase without a symbol. */
export function PhaseMark({phase}: {phase: string}) {
  const symbol = PHASE_SYMBOL[phase];
  return symbol
    ? <span className="report-sym" aria-hidden="true"><span className={`phase-symbol phase-symbol--${symbol}`} /></span>
    : null;
}

/** The symbol standing alone, always in its circle, for a phase the screen already names in
 *  words (#727). It is an image and not a button: it does nothing but say its name, on hover
 *  (`title`), on keyboard focus and on a tap. The name under it is drawn by CSS on :focus,
 *  so it also works in the saved report, which has no script. The script here keeps it on
 *  screen and lets Escape, or a press elsewhere, put it away (WCAG 1.4.13). */
export function PhaseSymbol({phase}: {phase: string}) {
  const msg = useMessage();
  const ref = useRef<HTMLSpanElement>(null);
  const [tip, setTip] = useState<TipPlacement | 'off' | null>(null);
  const shown = tip !== null && tip !== 'off';
  useEffect(() => {
    if (!shown) return;
    // A tap on plain text does not move focus on every phone, so the name would stay.
    const away = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) setTip('off');
    };
    document.addEventListener('pointerdown', away);
    return () => document.removeEventListener('pointerdown', away);
  }, [shown]);
  const show = (symbol: HTMLElement) => setTip(placeTip(symbol.getBoundingClientRect(), clipBounds(symbol)));
  const name = phaseLabel(msg, phase);
  const side = tip === null ? '' : tip === 'off' ? ' report-sym--tip-off' : tip.opensRight ? ' report-sym--tip-right' : ' report-sym--tip-left';
  return <span ref={ref} className={`report-sym${side}`} role="img" aria-label={name} title={name} data-name={name} tabIndex={0}
    style={shown && tip.width !== undefined ? {'--tip-width': `${tip.width}px`} as CSSProperties : undefined}
    onPointerDown={(event) => {
      if (event.pointerType === 'mouse') return;
      event.currentTarget.focus();
      show(event.currentTarget);  // already focused, its name put away: show it again
    }}
    onFocus={(event) => show(event.currentTarget)}
    onBlur={() => setTip(null)}
    onKeyDown={(event) => { if (event.key === 'Escape') setTip('off'); }}>
    <span className={`phase-symbol phase-symbol--${PHASE_SYMBOL[phase]}`} aria-hidden="true" />
  </span>;
}
