import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {consensusSignificant} from './statement-rankings';

type Statement = components['schemas']['ResultsStatement'];

/** The mark on a consensus statement that is significantly above two thirds (#699): a
 *  check after the text, its meaning in the tooltip and for screen readers. A listed
 *  statement without it is shown the same way, unmarked. */
export function ConsensusMark({statement, round}: {statement: Statement; round: 'initial' | 'informed'}) {
  const msg = useMessage();
  if (!consensusSignificant(statement, round)) return null;
  return <span className="report-consensus-mark" title={msg('report-consensus-significant')}>
    {' '}<span aria-hidden="true">✓</span>
    <span className="sr-only">{msg('report-consensus-significant')}</span>
  </span>;
}
