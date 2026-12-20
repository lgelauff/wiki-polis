import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {usePercentFormat} from '../../i18n/numbers';

type Statement = components['schemas']['ResultsStatement'];
type Publication = components['schemas']['ResultsReport']['publication'];

/** The rule under the clear-majority heading. The live preliminary view lists at 70%, a
 *  band edge (owner, 2026-12-18); the final report and a preview at two thirds. */
export function useClearMajorityRule(publication: Publication) {
  const msg = useMessage();
  const format = usePercentFormat();
  return publication === 'preliminary'
    ? msg('report-clear-majority-rule-banded', format(70, {digits: 0}))
    : msg('report-clear-majority-rule');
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
