import {useId, useState, type CSSProperties} from 'react';

import type {components} from '../../api/schema';
import {useLocale, useMessage} from '../../i18n/messages';
import {formatCount, useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {smallCountLimit} from './report-flows';
import {mostDivisive} from './report-sections';
import {answerLabel} from './results-support-line';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type Table = components['schemas']['AnswerTable'];
type Choice = NonNullable<Statement['viewerChoice']>;

/** A row or column header: the report calls a pass "no opinion". */
function tableAnswerLabel(msg: ReturnType<typeof useMessage>, choice: Choice) {
  return choice === 'pass' ? msg('report-col-no-opinion') : answerLabel(msg, choice);
}

/** The order of rows and columns the server uses for each table shape. */
const GRID = ['agree', 'pass', 'disagree'] as const;
const QUADRANTS = ['agree', 'disagree'] as const;

/** A cross table of answers as an HTML table, which is its own text equivalent. `own` is
 *  the viewer's own cell (row answer, column answer), marked by a label and a border.
 *  Before close each cell is a band of ten points, after close a whole percent. `shaded`
 *  is the opinion landscape's grid (#729): each box in a neutral grey as dark as its share,
 *  and a box of 1-4 people as "fewer than 5", without its share. `smallBox` is that 5 (#729),
 *  lowered on staging only (#741, ``smallCountLimit``). */
function AnswerTable({table, order, label, rowTitle, columnTitle, own, shaded = false, smallBox}: {
  table: Table; order: readonly Choice[]; label: string; rowTitle: string; columnTitle: string;
  own: readonly [Choice, Choice] | null; shaded?: boolean; smallBox: number;
}) {
  const msg = useMessage();
  const locale = useLocale();
  const format = useReportedPercentFormat();
  if (!table.percentages) return null;
  return <div className="lens-grid-scroll">
    <table className="lens-grid" aria-label={label}>
      <thead>
        <tr>
          <td colSpan={2} rowSpan={2} />
          <th scope="colgroup" colSpan={order.length} className="lens-grid-title">{columnTitle}</th>
        </tr>
        <tr>{order.map((choice) => <th scope="col" key={choice}>{tableAnswerLabel(msg, choice)}</th>)}</tr>
      </thead>
      <tbody>{order.map((rowChoice, row) => <tr key={rowChoice}>
        {row === 0 && <th scope="rowgroup" rowSpan={order.length} className="lens-grid-title">{rowTitle}</th>}
        <th scope="row">{tableAnswerLabel(msg, rowChoice)}</th>
        {order.map((columnChoice, column) => {
          const mine = own !== null && own[0] === rowChoice && own[1] === columnChoice;
          const count = table.counts?.[row]?.[column];
          const small = shaded && count !== undefined && count > 0 && count < smallBox;
          const share = table.percentages![row]![column]!;
          const style = shaded && !small && typeof share === 'number' ? {'--share': share} as CSSProperties : undefined;
          return <td key={columnChoice} className={`lens-cell${mine ? ' lens-cell--own' : ''}${shaded ? ' lens-cell--shaded' : ''}`} style={style}>
            {small
              ? <span className="lens-cell-share">{msg('results-count-under', formatCount(locale, smallBox))}</span>
              : <>
                <span className="lens-cell-share">{format(share)}</span>
                {table.counts && <span className="lens-cell-count">{msg('conv-participant-count', count!)}</span>}
              </>}
            {mine && <span className="lens-cell-own">{msg('results-lens-you')}</span>}
          </td>;
        })}
      </tr>)}</tbody>
    </table>
  </div>;
}

function useBaseText() {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  return (base: NonNullable<Table['base']>) => typeof base === 'number'
    ? msg('conv-participant-count', base)
    : msg('results-participant-range', formatCount(base));
}

/** The pair a reader without own answers opens on: the shown pair whose quadrants are
 *  closest to a quarter each, ties by the lower ids, as the server picks it for such a
 *  reader (answer_views.build_answer_pairs). Reads the exact counts, or the percentages
 *  where there are none. Null when no pair is shown. */
export function evenestPair(view: NonNullable<Report['answerPairs']>) {
  let best: {a: number; b: number; distance: number; base: number} | null = null;
  for (const pair of view.pairs) {
    const cells = (pair.quadrants.counts ?? pair.quadrants.percentages)?.flat();
    if (pair.quadrants.belowFloor || !cells) continue;
    const numbers = cells.map((cell) => typeof cell === 'number' ? cell : (cell.lower + cell.upper) / 2);
    const base = numbers.reduce((sum, cell) => sum + cell, 0);
    if (base <= 0) continue;
    // The distance from a quarter each is distance / (4 * base); compared crosswise, so
    // whole counts compare exactly.
    const distance = numbers.reduce((sum, cell) => sum + Math.abs(4 * cell - base), 0);
    const order = best === null ? -1 : distance * best.base - best.distance * base || pair.a - best.a || pair.b - best.b;
    if (order < 0) best = {a: pair.a, b: pair.b, distance, base};
  }
  return best && {a: best.a, b: best.b};
}

/** Two featured statements against each other in the informed opinion round (#229). The
 *  server sends this only where the consultation is large enough; the viewer's own cell
 *  comes from their own answers on the statement rows, when the server sent those.
 *  `landscape` is the final report's opinion landscape (#729): agree and disagree only, in
 *  greys, opening on the two most divisive statements. */
export function ResultsAnswerPairs({report, headingLevel, landscape = false}: {report: Report; headingLevel: 2 | 3; landscape?: boolean}) {
  const msg = useMessage();
  const baseText = useBaseText();
  const rowsId = useId();
  const columnsId = useId();
  const view = report.answerPairs ?? null;
  const offered = new Set(view?.pairs.flatMap((pair) => pair.quadrants.belowFloor ? [] : [`${pair.a}:${pair.b}`, `${pair.b}:${pair.a}`]));
  // The pairs are of featured statements, by their featured id (#760: a row may have none).
  const divisive = landscape ? mostDivisive(report).flatMap((statement) => statement.featuredStatementId ?? []) : [];
  const split = divisive.length > 1 && offered.has(`${divisive[0]}:${divisive[1]}`) ? {a: divisive[0]!, b: divisive[1]!} : null;
  const first = split ?? view?.default ?? view?.pairs[0] ?? null;
  // Until the reader picks a pair the view follows `first`, so a report drawn again
  // without the reader's own answers (#327) also opens on its own default.
  // A pair that is no longer in a refreshed report is dropped too.
  const [chosen, setPicked] = useState<{rows: number; columns: number} | null>(null);
  const picked = chosen && view?.pairs.some((pair) => (pair.a === chosen.rows && pair.b === chosen.columns)
    || (pair.a === chosen.columns && pair.b === chosen.rows)) ? chosen : null;
  const rows = picked?.rows ?? first?.a ?? null;
  const columns = picked?.columns ?? first?.b ?? null;
  const setRows = (value: number) => setPicked({rows: value, columns: columns!});
  const setColumns = (value: number) => setPicked({rows: rows!, columns: value});
  const [withPass, setWithPass] = useState(false);
  if (!view || rows === null || columns === null) return null;
  const ids = new Set(view.pairs.flatMap((pair) => [pair.a, pair.b]));
  const statements = report.statements.flatMap((statement) =>
    statement.featuredStatementId !== null && ids.has(statement.featuredStatementId) ? [{...statement, featuredStatementId: statement.featuredStatementId}] : []);
  const byId = new Map(statements.map((statement) => [statement.featuredStatementId, statement]));
  const stored = view.pairs.find((pair) => (pair.a === rows && pair.b === columns) || (pair.a === columns && pair.b === rows));
  if (!stored) return null;
  // The server stores each pair once, rows for `a`; turn it when the viewer put `b` in the rows.
  const turned = stored.a !== rows;
  const source = withPass && !landscape ? stored.grid : stored.quadrants;
  const turn = <Cell,>(matrix: Cell[][] | null) => matrix && turned ? matrix[0]!.map((_, column) => matrix.map((row) => row[column]!)) : matrix;
  const table: Table = {...source, percentages: turn(source.percentages), counts: turn(source.counts)};
  const order: readonly Choice[] = withPass && !landscape ? GRID : QUADRANTS;
  const personal = report.dataAvailability.personalLens;
  const mine = [byId.get(rows)?.viewerChoice ?? null, byId.get(columns)?.viewerChoice ?? null] as const;
  const own = personal && mine[0] !== null && mine[1] !== null && order.includes(mine[0]) && order.includes(mine[1])
    ? [mine[0], mine[1]] as const : null;
  const Heading = headingLevel === 2 ? 'h2' : 'h3';
  const heading = msg(landscape ? 'report-landscape-pair-heading' : 'results-lens-pairs-heading');
  const options = (other: number) => statements.map((statement) =>
    <option key={statement.featuredStatementId} value={statement.featuredStatementId} disabled={statement.featuredStatementId === other}>{statement.statement}</option>);
  return <section className="report-section lens-pairs">
    <Heading className={headingLevel === 2 ? 'report-section-heading' : 'report-section-sub-heading'}>{heading}</Heading>
    <p className="muted lens-note">{msg(landscape ? 'report-landscape-pair-intro' : 'results-lens-pairs-intro')}</p>
    <div className="lens-controls">
      <label htmlFor={rowsId}>{msg('results-lens-pairs-rows')}</label>
      <select id={rowsId} value={rows} onChange={(event) => setRows(Number(event.target.value))}>{options(columns)}</select>
      <label htmlFor={columnsId}>{msg('results-lens-pairs-columns')}</label>
      <select id={columnsId} value={columns} onChange={(event) => setColumns(Number(event.target.value))}>{options(rows)}</select>
      {!landscape && <label className="lens-check"><input type="checkbox" checked={withPass} onChange={(event) => setWithPass(event.target.checked)} /> {msg('results-lens-pairs-with-pass')}</label>}
    </div>
    <div aria-live="polite">
      {table.base === null
        ? <p className="muted lens-note">{msg('results-tally-few', report.dataAvailability.responseFloor)}</p>
        : <>
          <AnswerTable table={table} order={order} label={heading} own={own} shaded={landscape} smallBox={smallCountLimit(report)}
            rowTitle={byId.get(rows)?.statement ?? ''} columnTitle={byId.get(columns)?.statement ?? ''} />
          <p className="muted lens-note">{withPass && !landscape
            ? msg('results-lens-pair-base-grid', baseText(table.base))
            : msg('results-lens-pair-base-quadrants', baseText(table.base))}</p>
          {personal && !own && !landscape && <p className="muted lens-note">{msg('results-lens-pairs-own-unmarked')}</p>}
        </>}
    </div>
  </section>;
}
