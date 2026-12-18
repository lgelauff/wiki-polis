import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';

type Statement = components['schemas']['ResultsStatement'];

/** The mark on a clear-majority statement whose side is significantly above two thirds
 *  (#699): a check (agree) or a cross (disagree) after the text, in the colour of its side's vote-bar segment,
 *  its meaning in the tooltip and for screen readers. A listed statement without it is
 *  shown the same way, unmarked. */
export function ClearMajorityMark({statement}: {statement: Statement}) {
  const msg = useMessage();
  const mark = statement.clearMajority;
  if (!mark?.significant) return null;
  const label = mark.side === 'for'
    ? msg('report-clear-majority-for-mark')
    : msg('report-clear-majority-against-mark');
  return <span className={`report-clear-majority-mark report-clear-majority-mark--${mark.side}`} title={label}>
    {' '}<span aria-hidden="true">{mark.side === 'for' ? '✓' : '✗'}</span>
    <span className="sr-only">{label}</span>
  </span>;
}
