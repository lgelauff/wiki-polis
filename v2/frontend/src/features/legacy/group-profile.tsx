import type {components} from '../../api/schema';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';
import {useMessage} from '../../i18n/messages';
import {useReportedPercentFormat} from '../../i18n/numbers';

type Position = components['schemas']['ResultsGroupPosition'];
const PROFILE_LENGTH = 3;

/** Keep Polis's ranking and the server's published precision. Describe responses
 *  to the topic, without inferring traits or combining them with meta answers. */
export function GroupProfile({positions}: {positions: Position[]}) {
  const msg = useMessage();
  const format = useReportedPercentFormat();
  if (!positions.length) return <p className="muted">{msg('report-group-no-positions')}</p>;

  function describe(position: Position, index: number) {
    const statement = <bdi>{position.statement}</bdi>;
    const choice = position.choice === 'agree' ? msg('report-badge-agree') : msg('report-badge-disagree');
    return <p className="results-text" key={index}>
      {position.percentage === null
        ? withNodes(msg('report-group-position', nodeSlot(0), choice), statement)
        : withNodes(msg('report-group-response', nodeSlot(0), nodeSlot(1), nodeSlot(2)),
            statement, <span className="results-pct">{format(position.percentage)}</span>,
            <strong>{choice}</strong>)}
    </p>;
  }
  return <>
    {positions.slice(0, PROFILE_LENGTH).map(describe)}
    {positions.length > PROFILE_LENGTH && <details className="report-more">
      <summary>{msg('report-hl-more', positions.length - PROFILE_LENGTH)}</summary>
      {positions.slice(PROFILE_LENGTH).map(describe)}
    </details>}
  </>;
}
