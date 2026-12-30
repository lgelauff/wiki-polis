import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {usePercentFormat} from '../../i18n/numbers';

type Statement = components['schemas']['ResultsStatement'];

/** The rule under the clear-majority heading: 70% everywhere, in the preliminary view,
 *  the preview and the final report (owner, 2026-12-24). 70% is also a band edge, so the
 *  banded preliminary view's list says nothing its bands do not (owner, 2026-12-18). */
export function useClearMajorityRule() {
  const msg = useMessage();
  const format = usePercentFormat();
  return msg('report-clear-majority-rule-banded', format(70, {digits: 0}));
}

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
    <span className="sr-only">{`, ${label}`}</span>
  </span>;
}
