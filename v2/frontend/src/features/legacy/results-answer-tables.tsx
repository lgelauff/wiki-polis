import {useId, useState} from 'react';

import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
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
 *  Before close each cell is a band of ten points, after close a whole percent. */
function AnswerTable({table, order, label, rowTitle, columnTitle, own}: {
  table: Table; order: readonly Choice[]; label: string; rowTitle: string; columnTitle: string;
  own: readonly [Choice, Choice] | null;
}) {
  const msg = useMessage();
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
          return <td key={columnChoice} className={`lens-cell${mine ? ' lens-cell--own' : ''}`}>
            <span className="lens-cell-share">{format(table.percentages![row]![column]!)}</span>
            {table.counts && <span className="lens-cell-count">{msg('conv-participant-count', table.counts[row]![column]!)}</span>}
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

/** Two featured statements against each other in the informed opinion round (#229). The
 *  server sends this only where the consultation is large enough; the viewer's own cell
 *  comes from their own answers on the statement rows, when the server sent those. */
export function ResultsAnswerPairs({report, headingLevel}: {report: Report; headingLevel: 2 | 3}) {
  const msg = useMessage();
  const baseText = useBaseText();
  const rowsId = useId();
  const columnsId = useId();
  const view = report.answerPairs ?? null;
  const first = view?.default ?? view?.pairs[0] ?? null;
  const [rows, setRows] = useState<number | null>(first?.a ?? null);
  const [columns, setColumns] = useState<number | null>(first?.b ?? null);
  const [withPass, setWithPass] = useState(false);
  if (!view || rows === null || columns === null) return null;
  const ids = new Set(view.pairs.flatMap((pair) => [pair.a, pair.b]));
  const statements = report.statements.filter((statement) => ids.has(statement.featuredStatementId));
  const byId = new Map(statements.map((statement) => [statement.featuredStatementId, statement]));
  const stored = view.pairs.find((pair) => (pair.a === rows && pair.b === columns) || (pair.a === columns && pair.b === rows));
  if (!stored) return null;
  // The server stores each pair once, rows for `a`; turn it when the viewer put `b` in the rows.
  const turned = stored.a !== rows;
  const source = withPass ? stored.grid : stored.quadrants;
  const turn = <Cell,>(matrix: Cell[][] | null) => matrix && turned ? matrix[0]!.map((_, column) => matrix.map((row) => row[column]!)) : matrix;
  const table: Table = {...source, percentages: turn(source.percentages), counts: turn(source.counts)};
  const order: readonly Choice[] = withPass ? GRID : QUADRANTS;
  const personal = report.dataAvailability.personalLens;
  const mine = [byId.get(rows)?.viewerChoice ?? null, byId.get(columns)?.viewerChoice ?? null] as const;
  const own = personal && mine[0] !== null && mine[1] !== null && order.includes(mine[0]) && order.includes(mine[1])
    ? [mine[0], mine[1]] as const : null;
  const Heading = headingLevel === 2 ? 'h2' : 'h3';
  const heading = msg('results-lens-pairs-heading');
  const options = (other: number) => statements.map((statement) =>
    <option key={statement.featuredStatementId} value={statement.featuredStatementId} disabled={statement.featuredStatementId === other}>{statement.statement}</option>);
  return <section className="report-section lens-pairs">
    <Heading className={headingLevel === 2 ? 'report-section-heading' : 'report-section-sub-heading'}>{heading}</Heading>
    <p className="muted lens-note">{msg('results-lens-pairs-intro')}</p>
    <div className="lens-controls">
      <label htmlFor={rowsId}>{msg('results-lens-pairs-rows')}</label>
      <select id={rowsId} value={rows} onChange={(event) => setRows(Number(event.target.value))}>{options(columns)}</select>
      <label htmlFor={columnsId}>{msg('results-lens-pairs-columns')}</label>
      <select id={columnsId} value={columns} onChange={(event) => setColumns(Number(event.target.value))}>{options(rows)}</select>
      <label className="lens-check"><input type="checkbox" checked={withPass} onChange={(event) => setWithPass(event.target.checked)} /> {msg('results-lens-pairs-with-pass')}</label>
    </div>
    <div aria-live="polite">
      {table.base === null
        ? <p className="muted lens-note">{msg('results-tally-few', report.dataAvailability.responseFloor)}</p>
        : <>
          <AnswerTable table={table} order={order} label={heading} own={own}
            rowTitle={byId.get(rows)?.statement ?? ''} columnTitle={byId.get(columns)?.statement ?? ''} />
          <p className="muted lens-note">{withPass
            ? msg('results-lens-pair-base-grid', baseText(table.base))
            : msg('results-lens-pair-base-quadrants', baseText(table.base))}</p>
          {personal && !own && <p className="muted lens-note">{msg('results-lens-pairs-own-unmarked')}</p>}
        </>}
    </div>
  </section>;
}

/** For one featured statement, the answer in Explore against the answer in the informed
 *  opinion round (#229). Final report only; the server sends it only where it is offered. */
export function ResultsAnswerChanges({report}: {report: Report}) {
  const msg = useMessage();
  const baseText = useBaseText();
  const selectId = useId();
  const view = report.answerChanges ?? null;
  const [selected, setSelected] = useState<number | null>(
    view?.find((item) => item.table.base !== null)?.featuredStatementId ?? view?.[0]?.featuredStatementId ?? null,
  );
  if (!view || selected === null) return null;
  const table = view.find((item) => item.featuredStatementId === selected)?.table;
  if (!table) return null;
  const ids = new Set(view.map((item) => item.featuredStatementId));
  const statements = report.statements.filter((statement) => ids.has(statement.featuredStatementId));
  const delta = report.dataAvailability.personalLens
    ? statements.find((statement) => statement.featuredStatementId === selected)?.personalDelta ?? null : null;
  const kept = table.counts ? GRID.reduce((sum, _, index) => sum + table.counts![index]![index]!, 0) : null;
  const heading = msg('results-lens-changes-heading');
  return <section className="report-section lens-changes">
    <h2 className="report-section-heading">{heading}</h2>
    <p className="muted lens-note">{msg('results-lens-changes-intro')}</p>
    <div className="lens-controls">
      <label htmlFor={selectId}>{msg('report-col-statement')}</label>
      <select id={selectId} value={selected} onChange={(event) => setSelected(Number(event.target.value))}>
        {statements.map((statement) => <option key={statement.featuredStatementId} value={statement.featuredStatementId}>{statement.statement}</option>)}
      </select>
    </div>
    <div aria-live="polite">
      {table.base === null
        ? <p className="muted lens-note">{msg('results-tally-few', report.dataAvailability.responseFloor)}</p>
        : <>
          <AnswerTable table={table} order={GRID} label={heading} own={delta ? [delta.initial, delta.informed] : null}
            rowTitle={msg('report-col-initial')} columnTitle={msg('report-col-informed')} />
          <p className="muted lens-note">{msg('results-lens-change-base', baseText(table.base))}</p>
          {kept !== null && typeof table.base === 'number' && <p className="lens-note">{msg('results-lens-changes-summary', kept, table.base - kept)}</p>}
        </>}
    </div>
  </section>;
}
