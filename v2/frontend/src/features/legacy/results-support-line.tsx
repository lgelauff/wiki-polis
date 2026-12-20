import {useState} from 'react';

import type {components} from '../../api/schema';
import {useMessage, type Message} from '../../i18n/messages';
import {useParticipantCountFormat, usePercentFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {drawnMiddle} from './statement-rankings';

type Statement = components['schemas']['ResultsStatement'];
type Choice = NonNullable<Statement['viewerChoice']>;
type Percentages = NonNullable<NonNullable<Statement['informed']>['percentages']>;
type Responses = NonNullable<NonNullable<NonNullable<Statement['informed']>['counts']>['voters']>;

/** How many percentage points a mark needs to itself on its level. The mark is drawn this
 *  wide (in percent of the line), so two marks on one level never touch. */
export const MARK_WIDTH = 8;
const LEVEL_HEIGHT = 30;

/** Put each mark on the lowest level where it overlaps no other: statements with the same
 *  or nearly the same support stack upwards. Returns the level per id, 0 at the bottom. */
export function stackMarks(marks: {id: number; support: number}[]): Map<number, number> {
  const levels: number[] = [];  // the support of the last mark placed on each level
  const placed = new Map<number, number>();
  for (const mark of [...marks].sort((left, right) => left.support - right.support || left.id - right.id)) {
    let level = levels.findIndex((last) => mark.support - last >= MARK_WIDTH);
    if (level === -1) level = levels.length;
    levels[level] = mark.support;
    placed.set(mark.id, level);
  }
  return placed;
}

/** The report calls a pass "no opinion"; the participant pages call it "pass" (owner, 2026-12-20). */
export function ownAnswerLabel(msg: Message, choice: Choice | null, inReport = false): string {
  return choice === 'agree' ? msg('conv-p6-voted-agree')
    : choice === 'disagree' ? msg('conv-p6-voted-disagree')
    : choice === 'pass' ? msg(inReport ? 'report-col-no-opinion' : 'conv-p6-voted-pass')
    : msg('results-lens-not-answered');
}

/** The name of an answer, as on the response buttons. */
export function answerLabel(msg: Message, choice: Choice): string {
  return choice === 'agree' ? msg('conv-vote-agree')
    : choice === 'disagree' ? msg('conv-vote-disagree')
    : msg('conv-vote-pass');
}

/** The featured statements on one line from 0% to 100% support in the informed opinion
 *  round (#229). It draws only what the report already gives this viewer: the agree share,
 *  and the number of responses where the report shows counts. `personal` says the server
 *  sent the viewer's own answers; only then does a mark say how the viewer answered.
 *  Before the final report the agree share is a band: the mark sits at the band's middle,
 *  as a vote bar draws it, and the lowest band (under 10%) at 0. `inReport` is set in the
 *  final report, which calls a pass "no opinion"; the preliminary results call it "pass". */
export function ResultsSupportLine({statements, personal, floor, headingLevel, inReport = false}: {
  statements: Statement[]; personal: boolean; floor: number; headingLevel: 2 | 3; inReport?: boolean;
}) {
  const msg = useMessage();
  const format = usePercentFormat();
  const reported = useReportedPercentFormat();
  const formatCount = useParticipantCountFormat();
  const [selected, setSelected] = useState<number | null>(null);
  const shown = statements.flatMap((statement) => {
    const percentages = statement.informed?.percentages;
    return percentages ? [{statement, percentages, support: drawnMiddle(percentages.agree), responses: statement.informed?.counts?.voters ?? null}] : [];
  });
  if (shown.length === 0) return null;
  const withheld = statements.filter((statement) => statement.informed?.belowFloor).length;
  const levels = stackMarks(shown.map(({statement, support}) => ({id: statement.featuredStatementId, support})));
  const height = (Math.max(...levels.values()) + 1) * LEVEL_HEIGHT;
  const percentage = (value: number) => format(value, {digits: 0});
  const split = (percentages: Percentages) =>
    msg(inReport ? 'report-bar-title' : 'conv-bar-title', reported(percentages.agree), reported(percentages.disagree), reported(percentages.pass));
  // Before close a site admin's preview carries the number of responses as a range.
  const responsesText = (responses: Responses) => typeof responses === 'number'
    ? msg('results-lens-responses', responses)
    : msg('results-lens-responses-range', formatCount(responses));
  const hasCounts = shown.some(({responses}) => responses !== null);
  const numbersInMarks = shown.some(({responses}) => typeof responses === 'number');
  const current = shown.find(({statement}) => statement.featuredStatementId === selected);
  const Heading = headingLevel === 2 ? 'h2' : 'h3';
  const heading = msg('results-lens-support-heading');
  return <section className="report-section lens-support">
    <Heading className={headingLevel === 2 ? 'report-section-heading' : 'report-section-sub-heading'}>{heading}</Heading>
    <p className="muted lens-note">{msg('results-lens-support-intro')}</p>
    {numbersInMarks && <p className="muted lens-note">{msg('results-lens-count-note')}</p>}
    <div className="lens-line" role="group" aria-label={heading}>
      <div className="lens-line-plot" style={{height}}>
        {shown.map(({statement, percentages, support, responses}) => {
          const id = statement.featuredStatementId;
          return <button type="button" key={id}
            className={`lens-mark lens-mark--${personal ? statement.viewerChoice ?? 'none' : 'plain'}`}
            style={{insetInlineStart: `${support}%`, bottom: (levels.get(id) ?? 0) * LEVEL_HEIGHT}}
            aria-pressed={selected === id}
            onClick={() => setSelected(selected === id ? null : id)}>
            <span className="lens-mark-dot" aria-hidden="true">{typeof responses === 'number' ? responses : ''}</span>
            <span className="sr-only">{statement.statement}</span>
            <span className="sr-only">{split(percentages)}</span>
            {personal && <span className="sr-only">{ownAnswerLabel(msg, statement.viewerChoice, inReport)}</span>}
          </button>;
        })}
      </div>
      <div className="lens-line-axis" aria-hidden="true">
        <span>{percentage(0)}</span><span>{percentage(50)}</span><span>{percentage(100)}</span>
      </div>
    </div>
    {personal && <p className="muted lens-note lens-legend">
      <span>{msg('results-lens-own-legend')}</span>
      {(['agree', 'pass', 'disagree', null] as const).map((choice) => <span className="lens-legend-item" key={choice ?? 'none'}>
        <span className={`lens-mark-dot lens-mark-dot--${choice ?? 'none'}`} aria-hidden="true" />
        {ownAnswerLabel(msg, choice, inReport)}
      </span>)}
    </p>}
    <div className="lens-detail" aria-live="polite">
      {current && <>
        <p className="report-stmt-text">{msg('conv-results-quoted', current.statement.statement)}</p>
        <p className="lens-note">{split(current.percentages)}</p>
        {current.responses !== null && <p className="lens-note">{responsesText(current.responses)}</p>}
        {personal && <p className="lens-note">{current.statement.viewerChoice
          ? msg('conv-vote-you-voted', inReport && current.statement.viewerChoice === 'pass'
            ? msg('report-col-no-opinion') : answerLabel(msg, current.statement.viewerChoice))
          : msg('results-lens-not-answered')}</p>}
      </>}
    </div>
    {withheld > 0 && <p className="muted lens-note">{msg('results-lens-withheld', withheld, floor)}</p>}
    <details className="lens-table-details">
      <summary>{msg('results-lens-table-summary')}</summary>
      <table className="p6-results-table lens-table">
        <thead><tr>
          <th scope="col">{msg('report-col-statement')}</th>
          <th scope="col">{msg('results-lens-col-support')}</th>
          {hasCounts && <th scope="col">{msg('results-lens-col-responses')}</th>}
          {personal && <th scope="col">{msg('results-lens-col-yours')}</th>}
        </tr></thead>
        <tbody>{[...shown].sort((left, right) => right.support - left.support).map(({statement, percentages, responses}) =>
          <tr key={statement.featuredStatementId}>
            <th scope="row" className="lens-table-statement">{statement.statement}</th>
            <td>{reported(percentages.agree)}</td>
            {hasCounts && <td>{responses === null ? '' : typeof responses === 'number' ? responses : formatCount(responses)}</td>}
            {personal && <td>{ownAnswerLabel(msg, statement.viewerChoice, inReport)}</td>}
          </tr>)}</tbody>
      </table>
    </details>
  </section>;
}
