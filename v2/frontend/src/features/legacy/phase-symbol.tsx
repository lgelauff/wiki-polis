import {useMessage} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';

/** The four named phases with symbols. Organizer steps such as cleanup have none. */
export const PHASE_SYMBOL: Record<string, string> = {
  submission: 'explore', argument_mapping: 'arguments', informed_voting: 'informed-vote', public_results: 'report',
};

/** When the name is already present (including inside a tab), avoid a second
 *  announcement and tab stop. On touch, a tap focuses a standalone symbol. */
export function PhaseSymbol({phase, decorative = false, label}: {
  phase: string;
  decorative?: boolean;
  label?: string;
}) {
  const msg = useMessage();
  if (!Object.hasOwn(PHASE_SYMBOL, phase)) return null;
  const name = label ?? phaseLabel(msg, phase);
  const mark = <span className={`phase-symbol phase-symbol--${PHASE_SYMBOL[phase]}`} aria-hidden="true" />;
  if (decorative) return <span className="report-sym" aria-hidden="true">{mark}</span>;
  return <span className="report-sym" role="img" aria-label={name} data-name={name} tabIndex={0}
    onClick={event => event.currentTarget.focus()}>{mark}</span>;
}

const TAB_PHASE: Record<string, string> = {
  vote: 'submission', arguments: 'argument_mapping', 'informed-voting': 'informed_voting',
};

export function TabSymbol({tab}: {tab: string}) {
  const phase = TAB_PHASE[tab];
  return phase ? <PhaseSymbol phase={phase} decorative /> : null;
}
