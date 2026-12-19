import type {components} from '../../api/schema';

type Statement = components['schemas']['ResultsStatement'];
type VoteTally = NonNullable<Statement['initial']>;
type Percentages = NonNullable<VoteTally['percentages']>;
type OpinionRound = 'initial' | 'informed';
type ReportedPercentage = components['schemas']['ReportedPercentage'];

/** Where a percentage is drawn: the middle of its band before the final report, so the
 *  picture says no more than the label does. */
export function percentMidpoint(value: ReportedPercentage): number {
  return typeof value === 'number' ? value : (value.lower + value.upper) / 2;
}

/** How wide a band is drawn: the lowest band (under 10%) is drawn empty, as it ranks as
 *  nobody; any other band is drawn at its middle. */
export function drawnMiddle(value: ReportedPercentage): number {
  return typeof value !== 'number' && value.lower === 0 ? 0 : percentMidpoint(value);
}

/** The widths of a vote bar's three parts, out of 100. Band middles need not add up to
 *  100, so they are scaled to fill the bar; whole percentages are drawn as they are. */
export function voteBarWidths({agree, disagree, pass}: Percentages) {
  const middles = {agree: drawnMiddle(agree), disagree: drawnMiddle(disagree), pass: drawnMiddle(pass)};
  if ([agree, disagree, pass].every((value) => typeof value === 'number')) return middles;
  const scale = 100 / (middles.agree + middles.disagree + middles.pass);
  return {agree: middles.agree * scale, disagree: middles.disagree * scale, pass: middles.pass * scale};
}

/** What a percentage ranks by. Statements in the same band tie and keep the server's order;
 *  the lowest band (under 10%) counts as nobody, as 0% does in the final report. */
function rankValue(value: ReportedPercentage): number {
  return typeof value === 'number' ? value : value.lower;
}

function tallyFor(statement: Statement, round: OpinionRound): VoteTally | null {
  return round === 'initial' ? statement.initial : statement.informed;
}

export function rankOpinionStatements(statements: Statement[], round: OpinionRound) {
  // The server withholds a tally below the reporting floor (#233); only shown tallies rank.
  const available = statements.flatMap((statement) => {
    const percentages = tallyFor(statement, round)?.percentages;
    return percentages ? [{statement, percentages}] : [];
  });
  // Divisive means many people on both sides: rank by the smaller of agree and disagree.
  // A statement nobody agreed or nobody disagreed with is not divisive, whatever its pass share.
  const split = ({percentages}: {percentages: Percentages}) =>
    Math.min(rankValue(percentages.agree), rankValue(percentages.disagree));
  const divisive = available
    .filter((row) => split(row) > 0)
    .sort((left, right) => split(right) - split(left))
    .slice(0, 3)
    .map(({statement}) => statement);
  return {divisive};
}

/** The clear-majority list (#699) is the server's: at least two thirds of the responses
 *  agree (For) or disagree (Against) in the last round, at least 70% in the live
 *  preliminary view, whose bands have an edge there. Observed shares, no significance
 *  test. For first, then Against; within a side the larger share first, ties in statement
 *  order. */
export function rankClearMajority(statements: Statement[]): Statement[] {
  const listed = statements.flatMap((statement, order) => {
    const mark = statement.clearMajority;
    const percentages = mark && tallyFor(statement, mark.round)?.percentages;
    if (!mark || !percentages) return [];
    const share = rankValue(mark.side === 'for' ? percentages.agree : percentages.disagree);
    return [{statement, against: mark.side === 'against' ? 1 : 0, share, order}];
  });
  return listed
    .sort((left, right) => left.against - right.against || right.share - left.share || left.order - right.order)
    .map(({statement}) => statement);
}
