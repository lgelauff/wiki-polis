import type {ReactNode} from 'react';

import type {components} from '../../api/schema';
import {useLocale, useMessage} from '../../i18n/messages';
import {useDateFormat} from '../../i18n/dates';
import {formatCount, formatSignedCount, useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {phaseLabel} from '../../i18n/server-labels';
import {richHtml} from '../../i18n/rich-html';
import {listOf} from './conversation-read-pages';
import {ClearMajorityMark, useClearMajorityRule} from './clear-majority-mark';
import {FlowCard, smallCountLimit} from './report-flows';
import {percentMidpoint, rankClearMajority, voteBarWidths} from './statement-rankings';
import {wordDiff} from './text-diff';
import {statementNumber} from '../../statement-number';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type Tally = components['schemas']['VoteTally'];
type Round = 'initial' | 'informed';

/** Staging only (#741): results built with minimums lowered for testing say so at the top,
 *  in the page and in its saved copies, so they cannot pass for a real report. */
export function TestMinimumsBanner({lowered}: {lowered: components['schemas']['LowerMinimums'] | undefined}) {
  const msg = useMessage();
  if (!lowered) return null;
  return <p className="report-preview-banner" role="note"
    dangerouslySetInnerHTML={richHtml(msg('report-test-minimums-banner', lowered.responses, lowered.groupMembers))} />;
}

/** The phases the report names, each with its symbol (#720). The other route phases
 *  (featured selection, clean-up) are the organizers' steps and get no pill. */
const PHASE_SYMBOL: Record<string, string> = {
  submission: 'explore', argument_mapping: 'arguments', informed_voting: 'informed-vote', public_results: 'report',
};
const ROUND_PHASE: Record<Round, string> = {initial: 'submission', informed: 'informed_voting'};

/** Lists in Highlights stop at three statements; lists in Responses at five, the rest behind "more". */
const HIGHLIGHT_ROWS = 3;
const SECTION_ROWS = 5;
/** Where people split: both sides at least a quarter of the responses (mock-up v3). */
const SPLIT_SHARE = 25;

/** A phase symbol, always in its circle. The name is said once in the timeline and by the
 *  Highlights heading; elsewhere it comes on hover, tap or focus. */
export function PhaseSymbol({phase}: {phase: string}) {
  const msg = useMessage();
  const name = phaseLabel(msg, phase);
  return <span className="report-sym" role="img" aria-label={name} title={name} data-name={name} tabIndex={0}>
    <span className={`phase-symbol phase-symbol--${PHASE_SYMBOL[phase]}`} aria-hidden="true" />
  </span>;
}

function PhaseChip({phase}: {phase: string}) {
  const msg = useMessage();
  return <span className="report-phase-chip">
    <span className="report-sym" aria-hidden="true"><span className={`phase-symbol phase-symbol--${PHASE_SYMBOL[phase]}`} /></span>
    {phaseLabel(msg, phase)}
  </span>;
}

/** Previews report the round's status. Published reports specify when the route skipped it. */
export function informedRound(report: Report) {
  return report.dataAvailability.informedRound ?? 'included';
}

/** The rounds whose tallies the report shows, in order. */
function shownRounds(report: Report): Round[] {
  if (informedRound(report) !== 'included') return ['initial'];
  return report.statements.some((statement) => statement.initial) ? ['initial', 'informed'] : ['informed'];
}

function tallyOf(statement: Statement, round: Round) {
  return round === 'initial' ? statement.initial : statement.informed;
}

/** The last round sets every list (owner, 2026-12-18). */
function lastTally(report: Report, statement: Statement) {
  const rounds = shownRounds(report);
  return tallyOf(statement, rounds[rounds.length - 1]!);
}

/** Statements where agree and disagree are both at least a quarter of the last round's
 *  responses: the smallest gap first, ties in statement order. */
function rankSplit(report: Report) {
  return report.statements.flatMap((statement, order) => {
    const shares = lastTally(report, statement)?.percentages;
    if (!shares) return [];
    const [agree, disagree] = [percentMidpoint(shares.agree), percentMidpoint(shares.disagree)];
    return agree >= SPLIT_SHARE && disagree >= SPLIT_SHARE ? [{statement, gap: Math.abs(agree - disagree), order}] : [];
  }).sort((left, right) => left.gap - right.gap || byNumber(left, right)).map(({statement}) => statement);
}

/** Where people split, for the two statements the opinion landscape opens on (#729). */
export const mostDivisive = rankSplit;

/** Statements that gained support between the rounds: a positive tested shift (#728),
 *  the largest first, ties by statement number. */
function rankGained(report: Report) {
  if (shownRounds(report).length < 2) return [];
  return report.statements.flatMap((statement, order) => (statement.agreementShift ?? 0) > 0 ? [{statement, order}] : [])
    .sort((left, right) => right.statement.agreementShift! - left.statement.agreementShift! || byNumber(left, right))
    .map(({statement}) => statement);
}

/** The featured statements the server sent arguments for (#729). */
export function argued(report: Report) {
  return report.statements.filter((statement) => (statement.arguments?.for.length ?? 0) + (statement.arguments?.against.length ?? 0) > 0);
}

/** Whether the page has an opinion landscape: two statements together, opinion groups, or
 *  the note that the informed round is still to come (#729). */
export function hasLandscape(report: Report) {
  const informed = informedRound(report);
  return Boolean((report.resultsAvailable && informed === 'included' && report.answerPairs?.pairs.length)
    || report.opinionGroups.length || report.initialOpinionGroups?.length || informed === 'pending');
}

/** Ties go by statement number; a statement without one keeps the server's order. */
export function byNumber(left: {statement: Statement; order: number}, right: {statement: Statement; order: number}) {
  return (left.statement.number ?? Infinity) - (right.statement.number ?? Infinity) || left.order - right.order;
}

/** The statement's number, as organizers see it (#N). */
export function StatementNumber({statement}: {statement: Pick<Statement, 'number' | 'statement' | 'originalStatement'>}) {
  const msg = useMessage();
  const locale = useLocale();
  // A corrected statement (#600) carries a letter, as in "#14a": derived, nothing stored.
  return statement.number === null ? null
    : <span className="report-num">{msg('report-statement-number', formatCount(locale, statementNumber(statement.number)) + (isCorrected(statement) ? 'a' : ''))}</span>;
}

/** Whether the page shows the moderation note (#report-moderation): it sits in the
 *  participation summary, which needs results or a matched-rounds count. */
export function moderationNoteShown(report: Report) {
  return (report.resultsAvailable || report.participation.matchedRounds != null)
    && ((report.moderation.excludedStatements ?? 0) > 0 || (report.moderation.excludedParticipants ?? 0) > 0);
}

/** The tested change in agree between the rounds (#728): only where the server sends one. */
function ShiftNumber({statement}: {statement: Statement}) {
  const msg = useMessage();
  const locale = useLocale();
  const shift = statement.agreementShift;
  if (shift === null || shift === 0) return null;
  const label = msg(shift > 0 ? 'report-card-shift-up' : 'report-card-shift-down', Math.abs(shift));
  return <span className="report-card-shift" title={label}>
    <span aria-hidden="true">{formatSignedCount(locale, shift)}</span>
    <span className="sr-only">{label}</span>
  </span>;
}

/** A tally as the server sends it: withheld below `floor` responses, and without counts in
 *  the public view (#233). Percentages are whole numbers, rounded by the server; in a
 *  report preview they are bands, and the bar is drawn from their middles. Inside the
 *  bar only the larger of agree and disagree is labelled; the line under it gives all three. */
export function LegacyVoteBar({tally, floor}: {tally: Tally; floor: number}) {
  const {percentages, counts} = tally;
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  const participantCount = useParticipantCountFormat();
  if (!percentages) return <span className="p6-bar-label muted">{msg('results-tally-few', floor)}</span>;
  const widths = voteBarWidths(percentages);
  const [agree, pass, disagree] = [percentage(percentages.agree), percentage(percentages.pass), percentage(percentages.disagree)];
  // Before the final report a preview carries the number of responses as a range.
  const label = !counts ? msg('report-bar-shares-no-count', agree, disagree, pass)
    : typeof counts.voters === 'number' ? msg('report-bar-shares', agree, disagree, pass, counts.voters)
    : msg('report-bar-shares-range', agree, disagree, pass, participantCount(counts.voters));
  const title = msg('report-bar-title', agree, disagree, pass);
  const larger = widths.agree >= widths.disagree ? 'agree' : 'disagree';
  const inside = (side: 'agree' | 'disagree') => side === larger && widths[side] >= 12 ? (side === 'agree' ? agree : disagree) : null;
  return <>
    <div className="p6-vote-bar" title={title}>
      <div className="p6-bar-agree" style={{width: `${widths.agree}%`}}><span aria-hidden="true">{inside('agree')}</span></div>
      <div className="p6-bar-pass" style={{width: `${widths.pass}%`}} />
      <div className="p6-bar-disagree" style={{width: `${widths.disagree}%`}}><span aria-hidden="true">{inside('disagree')}</span></div>
    </div>
    <span className="p6-bar-label">{label}</span>
  </>;
}

/** The phases that ran, as pills in route order, each with its dates and the counts that
 *  belong to it. A phase that has not started is left out. */
export function ReportTimeline({report}: {report: Report}) {
  const msg = useMessage();
  const dates = useDateFormat();
  const formatRange = useParticipantCountFormat();
  const participants = (value: Report['participation']['initialRound']) => value === null ? null
    : typeof value === 'number' ? msg('conv-participant-count', value)
    : msg('results-participant-range', formatRange(value));
  const featured = report.resultsAvailable && informedRound(report) === 'included'
    ? msg('report-timeline-featured', report.statements.length) : null;
  const made = report.contributions;
  const count = (key: string, value: number | null | undefined) => value == null ? null : msg(key, value);
  const unpublished = made?.statements?.unpublished ?? 0;
  const explained = msg('report-timeline-unpublished-title', unpublished);
  // Screen readers read the sentence in place of "+N".
  const more = <>
    <span aria-hidden="true">{msg('report-timeline-unpublished', unpublished)}</span>
    <span className="sr-only">{explained}</span>
  </>;
  // "+N" leads to the moderation note when the page shows it with the same number;
  // otherwise it opens to the sentence, for keyboard and touch alike.
  const toNote = moderationNoteShown(report) && report.moderation.excludedStatements === unpublished;
  const statements = made?.statements ? <>
    {count('report-timeline-statements', made.statements.published)}
    {unpublished > 0 && <> {toNote
      ? <a className="report-step-more" href="#report-moderation">{more}</a>
      : <details className="report-step-more"><summary>{more}</summary><span aria-hidden="true">{explained}</span></details>}</>}
  </> : null;
  const counts: Record<string, ReactNode[]> = {
    submission: [participants(report.participation.initialRound), statements, count('report-timeline-responses', made?.responses.initial)],
    argument_mapping: [count('report-timeline-arguments', made?.arguments), featured],
    informed_voting: [participants(report.participation.informedRound), count('report-timeline-responses', made?.responses.informed), featured],
  };
  const phases = (report.phases ?? []).filter((phase) => phase.key in PHASE_SYMBOL && phase.state !== 'not_started');
  if (phases.length === 0) return null;
  return <ol className="report-steps" aria-label={msg('report-timeline-aria')}>
    {phases.map((phase, index) => {
      // A phase reached before phase changes were recorded has no dates (#599).
      const when = phase.state === 'running'
        ? (phase.startedAt ? msg('report-process-running-since', dates.date(phase.startedAt)) : msg('report-process-running'))
        : phase.startedAt && phase.endedAt ? msg('report-process-dates', dates.date(phase.startedAt), dates.date(phase.endedAt))
        : msg('report-process-dates-tbd');
      const lines = (counts[phase.key] ?? []).filter((line) => line !== null);
      // A pause: time passed between this phase's end and the next one's start.
      const next = phases[index + 1];
      const pause = Boolean(next && phase.endedAt && next.startedAt && Date.parse(phase.endedAt) < Date.parse(next.startedAt));
      return <li key={phase.key} className={pause ? 'report-step--pause' : undefined}>
        <div className="report-step-pill">
          <span className="report-step-name"><span className="report-sym" aria-hidden="true"><span className={`phase-symbol phase-symbol--${PHASE_SYMBOL[phase.key]}`} /></span>{phaseLabel(msg, phase.key)}</span>
          <span className="report-step-dates">{when}</span>
        </div>
        {lines.length > 0 && <ul className="report-step-counts">{lines.map((line, at) => <li key={at}>{line}</li>)}</ul>}
      </li>;
    })}
  </ol>;
}

/** A Highlights table: a column per round only when the table holds more than one. */
function HighlightTable({report, statements, caption, side}: {
  report: Report; statements: Statement[]; caption?: string; side: 'agree' | 'disagree';
}) {
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  const rounds = shownRounds(report).filter((round) => statements.some((statement) => tallyOf(statement, round)?.percentages));
  return <table className="report-hl-table">
    {caption && <caption>{caption}</caption>}
    <thead>
      <tr>
        <th scope="col" rowSpan={rounds.length > 1 ? 2 : 1}><span className="sr-only">{msg('report-col-statement')}</span></th>
        <th scope="colgroup" colSpan={rounds.length} className="report-hl-num">{msg(side === 'agree' ? 'report-hl-col-agree' : 'report-hl-col-disagree')}</th>
      </tr>
      {rounds.length > 1 && <tr>{rounds.map((round) => <th scope="col" className="report-hl-num" key={round}><PhaseSymbol phase={ROUND_PHASE[round]} /></th>)}</tr>}
    </thead>
    <tbody>{statements.map((statement) => <tr key={statement.statementId}>
      <th scope="row"><StatementNumber statement={statement} />{statement.statement}</th>
      {rounds.map((round) => {
        const shares = tallyOf(statement, round)?.percentages;
        return <td className="report-hl-num" key={round}>{shares ? percentage(shares[side]) : <span className="muted">—</span>}</td>;
      })}
    </tr>)}</tbody>
  </table>;
}

function HighlightPhases({report}: {report: Report}) {
  return <span className="report-hl-phases">{shownRounds(report).map((round) => <PhaseSymbol phase={ROUND_PHASE[round]} key={round} />)}</span>;
}

function Details({target}: {target: string}) {
  const msg = useMessage();
  return <a className="report-hl-details" href={`#${target}`}>{msg('report-hl-details')} <span className="dir-glyph" aria-hidden="true">→</span></a>;
}

/** Fixed sentences filled in from the counts; each points to its section. Only the
 *  highlights whose sections exist are built (#724): clear majority and where people split. */
export function ReportHighlights({report}: {report: Report}) {
  const msg = useMessage();
  const majority = rankClearMajority(report.statements);
  const agree = majority.filter((statement) => statement.clearMajority!.side === 'for');
  const disagree = majority.filter((statement) => statement.clearMajority!.side === 'against');
  const split = rankSplit(report);
  const gained = rankGained(report);
  const majorityLine = agree.length && disagree.length ? msg('report-hl-majority-both', agree.length, disagree.length)
    : agree.length ? msg('report-hl-majority-agree', agree.length)
    : disagree.length ? msg('report-hl-majority-disagree', disagree.length)
    : msg('report-hl-majority-none');
  // The count in each line is the full list; the table stops at HIGHLIGHT_ROWS and links the rest.
  const more = (rows: Statement[], target: string) => rows.length > HIGHLIGHT_ROWS
    && <p className="report-hl-more"><a href={`#${target}`}>{msg('report-hl-more', rows.length - HIGHLIGHT_ROWS)}</a></p>;
  return <section className="report-section report-highlights" aria-labelledby="report-highlights">
    <div className="report-hl-head">
      <h2 className="report-section-heading" id="report-highlights">{msg('report-hl-heading')}</h2>
      {/* A chip per round whose figures Highlights shows: the key to the symbols below. */}
      <p className="report-hl-key">{shownRounds(report).map((round) => <PhaseChip phase={ROUND_PHASE[round]} key={round} />)}</p>
    </div>
    <ul className="report-hl-list">
      <li>
        <p className="report-hl-line"><strong>{majorityLine}</strong></p>
        <p className="report-hl-meta"><HighlightPhases report={report} /><Details target="report-clear-majority" /></p>
        {agree.length > 0 && <HighlightTable report={report} statements={agree.slice(0, HIGHLIGHT_ROWS)} caption={msg('report-clear-majority-agree-heading')} side="agree" />}
        {more(agree, 'report-clear-majority')}
        {disagree.length > 0 && <HighlightTable report={report} statements={disagree.slice(0, HIGHLIGHT_ROWS)} caption={msg('report-clear-majority-disagree-heading')} side="disagree" />}
        {more(disagree, 'report-clear-majority')}
      </li>
      <li>
        <p className="report-hl-line"><strong>{split.length ? msg('report-hl-split', split.length) : msg('report-hl-split-none')}</strong></p>
        {split.length > 0 && <>
          <p className="report-hl-meta"><PhaseSymbol phase={ROUND_PHASE[shownRounds(report).at(-1)!]} /><Details target="report-split" /></p>
          <SplitTable report={report} statements={split.slice(0, HIGHLIGHT_ROWS)} />
          {more(split, 'report-split')}
        </>}
      </li>
      {shownRounds(report).length > 1 && <li>
        <p className="report-hl-line"><strong>{gained.length ? msg('report-hl-gained', gained.length) : msg('report-hl-gained-none')}</strong></p>
        {gained.length > 0 && <>
          <p className="report-hl-meta"><HighlightPhases report={report} /><Details target={report.answerChanges ? 'report-changed' : 'report-responses'} /></p>
          <HighlightTable report={report} statements={gained.slice(0, HIGHLIGHT_ROWS)} side="agree" />
          {more(gained, report.answerChanges ? 'report-changed' : 'report-responses')}
        </>}
      </li>}
      {report.opinionGroups.length > 0 && <GroupsHighlight report={report} />}
    </ul>
    <p className="report-hl-foot muted">{msg('report-hl-foot')} <a href="#report-how-to-read">{msg('report-howto-heading')}</a></p>
  </section>;
}

/** Opinion groups (#729): how many, their sizes, and per group (at most three) the
 *  statement that sets it apart most, as the server ranks them. Marked experimental. */
function GroupsHighlight({report}: {report: Report}) {
  const msg = useMessage();
  const locale = useLocale();
  const percentage = useReportedPercentFormat();
  const formatRange = useParticipantCountFormat();
  const groups = report.opinionGroups;
  const sizes = groups.map((group) => group.memberCount === null ? null
    : typeof group.memberCount === 'number' ? formatCount(locale, group.memberCount) : formatRange(group.memberCount));
  const line = sizes.every((size) => size !== null)
    ? msg('report-hl-groups', groups.length, listOf(locale, sizes as string[]))
    : msg('conv-groups-found', groups.length);
  const rows = groups.slice(0, HIGHLIGHT_ROWS).flatMap((group, index) => group.positions[0] ? [{position: group.positions[0], index}] : []);
  return <li>
    <p className="report-hl-line"><strong>{line}</strong> <span className="report-tag">{msg('report-groups-experimental')}</span></p>
    <p className="report-hl-meta"><PhaseSymbol phase={ROUND_PHASE[shownRounds(report).at(-1)!]} /><Details target="report-groups" /></p>
    {rows.length > 0 && <table className="report-hl-table">
      <thead><tr>
        <th scope="col"><span className="sr-only">{msg('report-col-statement')}</span></th>
        <th scope="col" className="report-hl-num">{msg('report-hl-col-group')}</th>
      </tr></thead>
      <tbody>{rows.map(({position, index}) => <tr key={index}>
        <th scope="row">{position.statement} <span className="muted">({msg('report-group-label', index + 1)})</span></th>
        <td className="report-hl-num">{position.percentage !== null && percentage(position.percentage)}{' '}
          {msg(position.choice === 'agree' ? 'report-badge-agree' : 'report-badge-disagree')}</td>
      </tr>)}</tbody>
    </table>}
  </li>;
}

function SplitTable({report, statements}: {report: Report; statements: Statement[]}) {
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  return <table className="report-hl-table">
    <thead><tr>
      <th scope="col"><span className="sr-only">{msg('report-col-statement')}</span></th>
      <th scope="col" className="report-hl-num">{msg('report-hl-col-agree')}</th>
      <th scope="col" className="report-hl-num">{msg('report-hl-col-disagree')}</th>
    </tr></thead>
    <tbody>{statements.map((statement) => {
      const shares = lastTally(report, statement)!.percentages!;
      return <tr key={statement.statementId}>
        <th scope="row"><StatementNumber statement={statement} />{statement.statement}</th>
        <td className="report-hl-num">{percentage(shares.agree)}</td>
        <td className="report-hl-num">{percentage(shares.disagree)}</td>
      </tr>;
    })}</tbody>
  </table>;
}

/** Whether the statement's text was corrected (#600): any statement, featured or not,
 *  that carries its original wording. A difference in spacing alone is no correction. */
export function isCorrected(statement: Pick<Statement, 'statement' | 'originalStatement'>) {
  return statement.originalStatement !== null
    && wordDiff(statement.originalStatement, statement.statement).some((part) => part.kind === 'removed' || part.kind === 'added');
}

/** A statement's text in a card of the report body, and in an opened statement family
 *  (owner Q57). A corrected one shows the correction inline, the removed words struck and
 *  the added ones underlined (#600, owner Q155); screen readers hear which is which, not
 *  only the styling. Everywhere else (table headings, captions, options) the report shows
 *  the corrected text only (owner, 2026-12-20). */
export function StatementLine({statement}: {statement: Pick<Statement, 'statement' | 'originalStatement'>}) {
  const msg = useMessage();
  if (!isCorrected(statement)) return <>{statement.statement}</>;
  return <>
    {wordDiff(statement.originalStatement!, statement.statement).map((part, index) => (
      part.kind === 'same' || part.kind === 'gap' ? <span key={index}>{part.text}</span>
        : part.kind === 'removed'
          ? <del key={index}><span className="sr-only">{msg('report-corrected-removed')} </span>{part.text}</del>
          : <ins key={index}><span className="sr-only">{msg('report-corrected-added')} </span>{part.text}</ins>
    ))}
  </>;
}

/** The line under a corrected statement's card: what was corrected and which responses count. */
export function CorrectedNote({statement}: {statement: Pick<Statement, 'statement' | 'originalStatement'>}) {
  const msg = useMessage();
  return isCorrected(statement) ? <p className="muted report-corrected-note" dangerouslySetInnerHTML={richHtml(msg('report-corrected-note'))} /> : null;
}

/** One statement: a bar per round it was in, each marked with its round's symbol when the
 *  report has two rounds. */
export function ResponseCard({report, statement, marked = false}: {report: Report; statement: Statement; marked?: boolean}) {
  const floor = report.dataAvailability.responseFloor;
  const rounds = shownRounds(report).filter((round) => tallyOf(statement, round));
  return <div className="report-card">
    <p className="report-stmt-text"><StatementNumber statement={statement} /><StatementLine statement={statement} />{marked && <ClearMajorityMark statement={statement} />}
      {shownRounds(report).length > 1 && <ShiftNumber statement={statement} />}</p>
    <CorrectedNote statement={statement} />
    {rounds.map((round) => <div className="report-card-round" key={round}>
      {shownRounds(report).length > 1 && <PhaseSymbol phase={ROUND_PHASE[round]} />}
      <div className="report-card-bar"><LegacyVoteBar tally={tallyOf(statement, round)!} floor={floor} /></div>
    </div>)}
  </div>;
}

function CardList({report, statements, marked}: {report: Report; statements: Statement[]; marked?: boolean}) {
  const msg = useMessage();
  const card = (statement: Statement) => <ResponseCard report={report} statement={statement} marked={marked ?? false} key={statement.statementId} />;
  return <>
    {statements.slice(0, SECTION_ROWS).map(card)}
    {statements.length > SECTION_ROWS && <details className="report-more">
      <summary>{msg('report-hl-more', statements.length - SECTION_ROWS)}</summary>
      {statements.slice(SECTION_ROWS).map(card)}
    </details>}
  </>;
}

/** Responses: the clear-majority lists (#699) and where people split, as statement cards. */
export function ReportResponses({report}: {report: Report}) {
  const msg = useMessage();
  const rule = useClearMajorityRule(report.publication);
  const majority = rankClearMajority(report.statements);
  const split = rankSplit(report);
  return <section className="report-section" aria-labelledby="report-responses">
    <h2 className="report-section-heading" id="report-responses">{msg('report-responses-heading')}</h2>
    <h3 className="report-section-sub-heading" id="report-clear-majority">{msg('report-clear-majority')} <HighlightPhases report={report} /></h3>
    <p className="muted report-rule">{rule}</p>
    {majority.length === 0 && <p>{msg('report-hl-majority-none')}</p>}
    {(['for', 'against'] as const).map((side) => {
      const rows = majority.filter((statement) => statement.clearMajority!.side === side);
      return rows.length > 0 && <div key={side}>
        <h4 className="report-section-sub-heading">{side === 'for'
          ? msg('report-clear-majority-agree-heading')
          : msg('report-clear-majority-disagree-heading')}</h4>
        <CardList report={report} statements={rows} marked />
      </div>;
    })}
    <h3 className="report-section-sub-heading" id="report-split">{msg('report-split-heading')} <HighlightPhases report={report} /></h3>
    <p className="muted report-rule">{msg('report-split-rule')}</p>
    {split.length === 0 ? <p>{msg('report-hl-split-none')}</p> : <CardList report={report} statements={split} />}
    <ChangedResponses report={report} />
  </section>;
}

/** Who changed their response (#728): a flow per featured statement, for every reader of
 *  the final report (the server sends the counts nowhere else). Largest tested shift first, ties
 *  by statement number; statements with too few people in both rounds last. */
function ChangedResponses({report}: {report: Report}) {
  const msg = useMessage();
  const changes = report.answerChanges;
  if (!changes || informedRound(report) !== 'included') return null;
  const byId = new Map(report.statements.map((statement, order) => [statement.featuredStatementId, {statement, order}]));
  const rows = changes.flatMap((change) => {
    const row = byId.get(change.featuredStatementId);
    return row ? [{...row, change, few: change.belowFloor || !change.counts}] : [];
  }).sort((left, right) => Number(left.few) - Number(right.few)
    || Math.abs(right.statement.agreementShift ?? 0) - Math.abs(left.statement.agreementShift ?? 0)
    || byNumber(left, right));
  const card = ({statement, change}: typeof rows[number]) => <FlowCard key={statement.statementId} change={change}
    statement={statement} floor={report.dataAvailability.responseFloor} personal={report.dataAvailability.personalLens}
    limit={smallCountLimit(report)} number={<StatementNumber statement={statement} />} shift={<ShiftNumber statement={statement} />} />;
  return <>
    <h3 className="report-section-sub-heading" id="report-changed">{msg('report-changed-heading')} <span className="report-hl-phases">
      <PhaseSymbol phase="submission" /><span aria-hidden="true">→</span><PhaseSymbol phase="informed_voting" /></span></h3>
    <p className="muted report-rule">{msg('report-changed-intro')}</p>
    {rows.slice(0, SECTION_ROWS).map(card)}
    {rows.length > SECTION_ROWS && <details className="report-more">
      <summary>{msg('report-hl-more', rows.length - SECTION_ROWS)}</summary>
      {rows.slice(SECTION_ROWS).map(card)}
    </details>}
  </>;
}

/** "In this report": a link to each part the page has, in page order. */
export function ReportContents({report}: {report: Report}) {
  const msg = useMessage();
  const parts: [string, string][] = report.resultsAvailable ? [
    ['report-highlights', msg('report-hl-heading')],
    ['report-responses', msg('report-responses-heading')],
    ...(report.statementFamilies ? [['report-families', msg('report-families-heading')] as [string, string]] : []),
    ...(argued(report).length > 0 || report.publication === 'preview' ? [['report-arguments', msg('report-argmap-heading')] as [string, string]] : []),
  ] : [];
  if (hasLandscape(report)) parts.push(['report-landscape', msg('report-landscape-heading')]);
  parts.push(['report-how-to-read', msg('report-howto-heading')]);
  return <nav className="report-contents" aria-labelledby="report-contents">
    <h2 className="report-contents-heading" id="report-contents">{msg('report-contents-heading')}</h2>
    <ul>{parts.map(([id, label]) => <li key={id}><a href={`#${id}`}>{label}</a></li>)}</ul>
  </nav>;
}

/** The legend and one example per kind of box. The examples are pictures: the text beside
 *  each says the same, so they are hidden from screen readers. */
export function ReadingGuide({report}: {report: Report}) {
  const msg = useMessage();
  const example = report.statements.find((statement) => lastTally(report, statement)?.percentages);
  return <>
    <h3 className="report-section-sub-heading">{msg('report-legend-heading')}</h3>
    <ul className="report-legend">
      <li><span className="report-swatch report-swatch--agree" aria-hidden="true" />{msg('report-badge-agree')}</li>
      <li><span className="report-swatch report-swatch--pass" aria-hidden="true" />{msg('report-legend-no-opinion')}</li>
      <li><span className="report-swatch report-swatch--disagree" aria-hidden="true" />{msg('report-badge-disagree')}</li>
      <li><span className="report-clear-majority-mark report-clear-majority-mark--for" aria-hidden="true">✓</span>{msg('report-clear-majority-for-mark')}</li>
      <li><span className="report-clear-majority-mark report-clear-majority-mark--against" aria-hidden="true">✗</span>{msg('report-clear-majority-against-mark')}</li>
      {Object.keys(PHASE_SYMBOL).map((phase) => <li key={phase}><PhaseChip phase={phase} /></li>)}
    </ul>
    {report.statements.some(isCorrected) && <p className="muted report-rule">{msg('report-howto-corrected')}</p>}
    <h3 className="report-section-sub-heading">{msg('report-examples-heading')}</h3>
    <div className="report-example">
      <h4 className="report-section-sub-heading">{msg('report-example-card-heading')}</h4>
      <p className="muted">{msg('report-example-card-body')}</p>
      {example?.number != null && <p className="muted">{msg('report-example-card-number')}</p>}
      {report.statements.some((statement) => statement.agreementShift !== null) && <p className="muted">{msg('report-example-card-shift', report.dataAvailability.responseFloor)}</p>}
      {example && <div className="report-example-box" aria-hidden="true" inert><ResponseCard report={report} statement={example} /></div>}
    </div>
    {report.answerChanges && <div className="report-example">
      <h4 className="report-section-sub-heading">{msg('report-changed-heading')}</h4>
      <p className="muted">{msg('report-example-flow-body', smallCountLimit(report), report.dataAvailability.responseFloor)}</p>
    </div>}
    <div className="report-example">
      <h4 className="report-section-sub-heading">{msg('report-example-table-heading')}</h4>
      <p className="muted">{msg('report-example-table-body')}</p>
      {example && <div className="report-example-box" aria-hidden="true" inert><HighlightTable report={report} statements={[example]} side="agree" /></div>}
    </div>
  </>;
}
