import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';
import {OwnNumber} from './report-own-number';
import {voteBarWidths} from './statement-rankings';

type Tally = components['schemas']['VoteTally'];

/** A tally as the server sends it: withheld below `floor` responses, and without counts in
 *  the public view (#233). Percentages are whole numbers, rounded by the server; in a
 *  report preview they are bands, and the bar is drawn from their middles. Inside the
 *  bar only the larger of agree and disagree is labelled; the line under it gives all three. */
export function LegacyVoteBar({tally, floor, own}: {
  tally: Tally;
  floor: number;
  own?: components['schemas']['ResultsStatement']['viewerChoice'];
}) {
  const {percentages, counts} = tally;
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  const participantCount = useParticipantCountFormat();
  if (!percentages) return <span className="p6-bar-label muted">{msg('results-tally-few', floor)}</span>;
  const widths = voteBarWidths(percentages);
  const [agree, pass, disagree] = [percentage(percentages.agree), percentage(percentages.pass), percentage(percentages.disagree)];
  // Before the final report a preview carries the number of responses as a range.
  const shares = {agree, pass, disagree};
  const values = (['agree', 'disagree', 'pass'] as const).map(side =>
    side === own ? nodeSlot(0) : shares[side]);
  const label = !counts ? msg('report-bar-shares-no-count', ...values)
    : typeof counts.voters === 'number' ? msg('report-bar-shares', ...values, counts.voters)
    : msg('report-bar-shares-range', ...values, participantCount(counts.voters));
  const title = msg('report-bar-title', agree, disagree, pass);
  const larger = widths.agree >= widths.disagree ? 'agree' : 'disagree';
  const inside = (side: 'agree' | 'disagree') => side === larger && widths[side] >= 12 ? (side === 'agree' ? agree : disagree) : null;
  return <>
    <div className="p6-vote-bar" title={title}>
      <div className="p6-bar-agree" style={{width: `${widths.agree}%`}}><span aria-hidden="true">{inside('agree')}</span></div>
      <div className="p6-bar-pass" style={{width: `${widths.pass}%`}} />
      <div className="p6-bar-disagree" style={{width: `${widths.disagree}%`}}><span aria-hidden="true">{inside('disagree')}</span></div>
    </div>
    <span className="p6-bar-label">{own
      ? withNodes(label, <OwnNumber label={msg('report-own-response')}>{shares[own]}</OwnNumber>)
      : label}</span>
  </>;
}
