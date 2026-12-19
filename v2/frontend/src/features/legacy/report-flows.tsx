import type {ReactNode} from 'react';

import type {components} from '../../api/schema';
import {useLocale, useMessage, type Message} from '../../i18n/messages';
import {formatCount} from '../../i18n/numbers';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type Change = NonNullable<Report['answerChanges']>[number];

/** The order of the server's change table, rows (Explore) and columns (informed opinion):
 *  agree, no opinion, disagree. The same order runs from top to bottom in each pill. */
const CHOICES = ['agree', 'pass', 'disagree'] as const;
type Choice = typeof CHOICES[number];
/** Moves of fewer people than this are not given one by one (owner, 2026-12-18). */
export const SMALL_MOVE = 5;

export function choiceLabel(msg: Message, choice: Choice) {
  return choice === 'agree' ? msg('report-badge-agree')
    : choice === 'pass' ? msg('report-legend-no-opinion') : msg('report-badge-disagree');
}

type Move = {from: number; to: number; people: number};


/** The people who gave a different response in the second round, one entry per move, in
 *  the table's order. Those who kept their response are not moves. */
export function movesOf(counts: number[][]): Move[] {
  return counts.flatMap((row, from) => row.flatMap((people, to) => from !== to && people > 0 ? [{from, to, people}] : []));
}

/** The two pills and the bands between them. A pill is everyone who responded in both
 *  rounds, split by response at its true size; a band is the people who made one move,
 *  in the colour of the response they came from. A picture only: the numbers are in the
 *  list beside it, and each band names its move on hover. */
function FlowPicture({counts}: {counts: number[][]}) {
  const msg = useMessage();
  const locale = useLocale();
  const total = counts.reduce((sum, row) => sum + row.reduce((a, b) => a + b, 0), 0);
  const height = 100;
  const scale = (people: number) => people / total * height;
  const rowSums = counts.map((row) => row.reduce((a, b) => a + b, 0));
  const columnSums = CHOICES.map((_, column) => counts.reduce((sum, row) => sum + row[column]!, 0));
  const tops = (sums: number[]) => sums.map((_, index) => scale(sums.slice(0, index).reduce((a, b) => a + b, 0)));
  const [leftTop, rightTop] = [tops(rowSums), tops(columnSums)];
  const leftUsed = [0, 0, 0];
  const rightUsed = [0, 0, 0];
  const bands = movesOf(counts).map((move) => {
    const band = scale(move.people);
    const y0 = leftTop[move.from]! + leftUsed[move.from]!;
    const y1 = rightTop[move.to]! + rightUsed[move.to]!;
    leftUsed[move.from]! += band;
    rightUsed[move.to]! += band;
    const people = move.people < SMALL_MOVE ? msg('results-count-under', formatCount(locale, SMALL_MOVE)) : formatCount(locale, move.people);
    return <path key={`${move.from}-${move.to}`} className={`report-flow-band report-flow-band--${CHOICES[move.from]}`}
      d={`M14 ${y0}C60 ${y0} 60 ${y1} 106 ${y1}L106 ${y1 + band}C60 ${y1 + band} 60 ${y0 + band} 14 ${y0 + band}Z`}>
      <title>{msg('report-changed-move', choiceLabel(msg, CHOICES[move.from]!), choiceLabel(msg, CHOICES[move.to]!), people)}</title>
    </path>;
  });
  const pill = (x: number, sums: number[], top: number[]) => <g>
    {CHOICES.map((choice, index) => sums[index]! > 0 && <rect key={choice} className={`report-flow-seg report-flow-seg--${choice}`}
      x={x} y={top[index]} width={14} height={scale(sums[index]!)} />)}
  </g>;
  return <svg className="report-flow-svg" viewBox={`0 0 120 ${height}`} preserveAspectRatio="none" role="presentation">
    {pill(0, rowSums, leftTop)}
    {pill(106, columnSums, rightTop)}
    {bands}
  </svg>;
}

/** One statement's flow, or the grey pills that say there is not enough information. */
export function FlowCard({change, statement, floor, personal, number, shift}: {
  change: Change; statement: Statement; floor: number; personal: boolean; number: ReactNode; shift: ReactNode;
}) {
  const msg = useMessage();
  const locale = useLocale();
  const counts = change.table.counts;
  const symbols = <div className="report-flow-symbols" aria-hidden="true">
    <span className="report-sym"><span className="phase-symbol phase-symbol--explore" /></span>
    <span className="report-sym"><span className="phase-symbol phase-symbol--informed-vote" /></span>
  </div>;
  if (change.table.belowFloor || !counts) {
    const why = msg('report-changed-too-few-title', floor);
    return <div className="report-card report-flow-card">
      <div><p className="report-stmt-text">{number}{statement.statement}</p></div>
      <div className="report-flow">
        {symbols}
        <div className="report-flow-few" title={why}>
          <span aria-hidden="true">{msg('report-changed-too-few')}</span>
          <span className="sr-only">{why}</span>
        </div>
      </div>
    </div>;
  }
  const total = counts.reduce((sum, row) => sum + row.reduce((a, b) => a + b, 0), 0);
  const moves = movesOf(counts);
  const changed = moves.reduce((sum, move) => sum + move.people, 0);
  const count = (people: number) => formatCount(locale, people);
  const small = msg('results-count-under', count(SMALL_MOVE));
  // The largest move; ties go to the first in the table's order.
  const largest = moves.reduce<Move | null>((best, move) => !best || move.people > best.people ? move : best, null);
  const delta = personal ? statement.personalDelta : null;
  return <div className="report-card report-flow-card">
    <div>
      <p className="report-stmt-text">{number}{statement.statement}{shift}</p>
      <details className="report-more">
        <summary>{msg('report-changed-summary', count(changed), count(total))}</summary>
        <ul className="report-flow-moves">
          {moves.map((move) => <li key={`${move.from}-${move.to}`}>{msg('report-changed-move',
            choiceLabel(msg, CHOICES[move.from]!), choiceLabel(msg, CHOICES[move.to]!),
            move.people < SMALL_MOVE ? small : count(move.people))}</li>)}
          <li>{msg('report-changed-kept', count(total - changed))}</li>
        </ul>
      </details>
      <p className="report-flow-sentence">{largest
        ? msg('report-changed-largest', choiceLabel(msg, CHOICES[largest.from]!), choiceLabel(msg, CHOICES[largest.to]!))
        : msg('report-changed-none')}</p>
      {delta && <p className="report-flow-you">{msg('report-changed-you', choiceLabel(msg, delta.initial as Choice), choiceLabel(msg, delta.informed as Choice))}</p>}
    </div>
    <div className="report-flow" aria-hidden="true">
      {symbols}
      <FlowPicture counts={counts} />
    </div>
  </div>;
}
