import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';

type Statement = components['schemas']['ResultsStatement'];

/** The mark on every clear-majority statement (#699): a check (agree) or a cross
 *  (disagree) after the text, in the colour of its side's vote-bar segment, its meaning in
 *  the tooltip and for screen readers. No significance test (owner, 2026-12-18). */
export function ClearMajorityMark({statement}: {statement: Statement}) {
  const msg = useMessage();
  const mark = statement.clearMajority;
  if (!mark) return null;
  const label = mark.side === 'for'
    ? msg('report-clear-majority-for-mark')
    : msg('report-clear-majority-against-mark');
  return <span className={`report-clear-majority-mark report-clear-majority-mark--${mark.side}`} title={label}>
    {' '}<span aria-hidden="true">{mark.side === 'for' ? '✓' : '✗'}</span>
    <span className="sr-only">{label}</span>
  </span>;
}
