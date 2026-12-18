import type {components} from '../../api/schema';
import {LegacyShell} from './legacy-shell';
import {InternalLink} from '../../internal-link';
import {useLocale, useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {useDateFormat} from '../../i18n/dates';
import {formatCount, useParticipantCountFormat, usePercentFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {outputMethod, outputPhase, phaseLabel} from '../../i18n/server-labels';
import {listOf} from './conversation-read-pages';
import {ResultsAnswerChanges, ResultsAnswerPairs} from './results-answer-tables';
import {ResultsSupportLine} from './results-support-line';
import {rankClearMajority, rankOpinionStatements, voteBarWidths} from './statement-rankings';
import {ClearMajorityMark, useClearMajorityRule} from './clear-majority-mark';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type Tally = components['schemas']['VoteTally'];
type GroupCell = components['schemas']['ResultsGroupCell'];
type InformedRound = NonNullable<Report['dataAvailability']['informedRound']>;

/** Previews report the round's status. Published reports specify when the route skipped it. */
function informedRound(report: Report): InformedRound {
  return report.dataAvailability.informedRound ?? 'included';
}

/** The method line of a site admin's preview, chosen from the rounds the preview uses
 *  (`context.sources`), so it never names a round the page does not show (#598). The
 *  Explore wording fits only the case it describes: Explore tallies and arguments, with the
 *  informed opinion round still to come. Any other mix, such as a running Arguments phase
 *  (no arguments yet) or a process without an informed round, gets the general line. */
function previewMethod(msg: Message, report: Report): string {
  const sources = report.context.sources;
  const informed = informedRound(report);
  if (sources === undefined) return informed === 'included' ? msg('report-method-preview') : msg('report-method-preview-explore');
  if (sources.includes('informed_voting')) return msg('report-method-preview');
  if (sources.includes('submission') && sources.includes('argument_mapping') && informed === 'pending') return msg('report-method-preview-explore');
  return msg('report-method-preview-partial');
}

const NO_ARGUMENTS = {for: [], against: []};

function truncated(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

/** A tally as the server sends it: withheld below `floor` responses, and without counts in
 *  the public view (#233). Percentages are whole numbers, rounded by the server; in a
 *  site admin's preview they are bands, and the bar is drawn from their middles. */
function LegacyVoteBar({tally, floor}: {tally: Tally; floor: number}) {
  const {percentages, counts} = tally;
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  const participantCount = useParticipantCountFormat();
  if (!percentages) return <span className="p6-bar-label muted">{msg('results-tally-few', floor)}</span>;
  const widths = voteBarWidths(percentages);
  const [agree, pass, disagree] = [percentage(percentages.agree), percentage(percentages.pass), percentage(percentages.disagree)];
  // Before the final report a preview carries the number of responses as a range.
  const label = !counts ? msg('conv-bar-shares', agree, disagree, pass)
    : typeof counts.voters === 'number' ? msg('report-bar-shares', agree, disagree, pass, counts.voters)
    : msg('report-bar-shares-range', agree, disagree, pass, participantCount(counts.voters));
  const title = msg('report-bar-title', percentage(percentages.agree), percentage(percentages.disagree), percentage(percentages.pass));
  return <>
    <div className="p6-vote-bar" title={title}>
      <div className="p6-bar-agree" style={{width: `${widths.agree}%`}} />
      <div className="p6-bar-disagree" style={{width: `${widths.disagree}%`}} />
      <div className="p6-bar-pass" style={{width: `${widths.pass}%`}} />
    </div>
    <span className="p6-bar-label">{label}</span>
  </>;
}

function PlaceholderSections() {
  const msg = useMessage();
  return <>
    <div className="report-section">
      <h2 className="report-section-heading">{msg('report-intro-heading')}</h2>
      <p className="report-placeholder"><em>{msg('report-intro-placeholder')}</em></p>
    </div>
  </>;
}

function ProcessTimeline({report}: {report: Report}) {
  const dates = useDateFormat();
  const msg = useMessage();
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-process-heading')}</h2>
    <div className="report-timeline">
      <div className="report-timeline-item">
        <span className="report-timeline-label">{msg('report-process-opened')}</span>
        <span className="report-timeline-value">{dates.date(report.openedAt)}</span>
      </div>
      {/* A bundle newer than the server (served before a backend restart) gets no phases. */}
      {(report.phases ?? []).map((phase) => {
        // A phase reached before phase changes were recorded has no dates (#599).
        const undated = phase.state === 'ended' && !(phase.startedAt && phase.endedAt);
        const value = phase.state === 'not_started' ? msg('report-process-not-started')
          : phase.state === 'running' ? (phase.startedAt
            ? msg('report-process-running-since', dates.date(phase.startedAt))
            : msg('report-process-running'))
          : undated ? msg('report-process-dates-tbd')
          : msg('report-process-dates', dates.date(phase.startedAt!), dates.date(phase.endedAt!));
        const muted = phase.state === 'not_started' || undated;
        return <div className={`report-timeline-item${muted ? ' report-timeline-item--placeholder' : ''}`} key={phase.key}>
          <span className="report-timeline-label">{phaseLabel(msg, phase.key)}</span>
          <span className={`report-timeline-value${muted ? ' report-placeholder-inline' : ''}`}>{value}</span>
        </div>;
      })}
      {report.closedAt && <div className="report-timeline-item">
        <span className="report-timeline-label">{msg('report-process-closed')}</span>
        <span className="report-timeline-value">{dates.date(report.closedAt)}</span>
      </div>}
    </div>
  </div>;
}

function ParticipationSummary({report}: {report: Report}) {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  const statements = report.moderation.excludedStatements ?? 0;
  const participants = report.moderation.excludedParticipants ?? 0;
  const moderationSummary = `${msg('report-moderation-applied')} ${statements > 0 ? msg('report-moderation-stmts', statements) : ''}${participants > 0 ? ` ${msg('report-moderation-parts', participants)}` : ''}`;
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-participation-heading')}</h2>
    <div className="report-stats-row">
      {report.participation.initialRound !== null && <div className="report-stat">
        <span className="report-stat-value">{formatCount(report.participation.initialRound)}</span>
        <span className="report-stat-label">{msg('report-participation-p2')}</span>
      </div>}
      {report.participation.informedRound !== null && <div className="report-stat">
        <span className="report-stat-value">{formatCount(report.participation.informedRound)}</span>
        <span className="report-stat-label">{msg('report-participation-p6')}</span>
      </div>}
      {report.participation.matchedRounds != null && <div className="report-stat">
        <span className="report-stat-value">{formatCount(report.participation.matchedRounds)}</span>
        <span className="report-stat-label">{msg('report-participation-both')}</span>
      </div>}
    </div>
    {(statements > 0 || participants > 0) && <p className="report-moderation-note muted">{moderationSummary}</p>}
    {!report.dataAvailability.detailedCounts && <p className="muted" style={{fontSize: 13, marginTop: '.5rem'}}>{msg('report-participation-unavailable')}</p>}
  </div>;
}

/** The clear-majority list (#699), set by the last round (owner, 2026-12-18). When that is
 *  the informed opinion round, each statement's Explore bar is shown under it. */
function ClearMajority({statements, floor, publication}: {statements: Statement[]; floor: number; publication: Report['publication']}) {
  const msg = useMessage();
  const rule = useClearMajorityRule(publication);
  const listed = rankClearMajority(statements);
  if (listed.length === 0) return null;
  const barLabel = {fontSize: 12, margin: '.25rem 0 0'};
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-clear-majority')}</h2>
    <p className="muted" style={{fontSize: 13, marginBottom: '.75rem'}}>{rule}</p>
    {(['for', 'against'] as const).map((side) => {
      const rows = listed.filter((statement) => statement.clearMajority!.side === side);
      return rows.length > 0 && <div key={side}>
        <h3 className="report-section-sub-heading">{side === 'for'
          ? msg('report-clear-majority-agree-heading')
          : msg('report-clear-majority-disagree-heading')}</h3>
        {rows.map((statement) => <div className="report-stmt-row" key={`clear-majority-${statement.featuredStatementId}`}>
          <p className="report-stmt-text">{statement.statement}<ClearMajorityMark statement={statement} /></p>
          {statement.clearMajority!.round === 'informed' && statement.initial
            ? <>
              <p className="muted" style={barLabel}>{msg('report-col-informed')}</p>
              <LegacyVoteBar tally={statement.informed!} floor={floor} />
              <p className="muted" style={barLabel}>{msg('report-col-initial')}</p>
              <LegacyVoteBar tally={statement.initial} floor={floor} />
            </>
            : <LegacyVoteBar tally={(statement.clearMajority!.round === 'informed' ? statement.informed : statement.initial)!} floor={floor} />}
        </div>)}
      </div>;
    })}
  </div>;
}

function InitialOpinions({statements, floor}: {statements: Statement[]; floor: number}) {
  const msg = useMessage();
  const {divisive} = rankOpinionStatements(statements, 'initial');
  if (divisive.length === 0) return null;
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-initial-heading')} <span className="report-section-sub">{msg('report-initial-sub')}</span></h2>
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-initial-intro')}</p>
    <h3 className="report-section-sub-heading">{msg('report-most-divisive')}</h3>
    <p className="muted" style={{fontSize: 13, marginBottom: '.75rem'}}>{msg('report-divisive-intro')}</p>
    {divisive.map((statement) => <div className="report-stmt-row" key={`divisive-${statement.featuredStatementId}`}>
      <p className="report-stmt-text">{statement.statement}</p>
      <LegacyVoteBar tally={statement.initial!} floor={floor} />
    </div>)}
  </div>;
}

/** A section that needs the informed opinion round, before that round has taken place. */
function InformedRoundPending({heading, sub}: {heading: string; sub?: string}) {
  const msg = useMessage();
  return <div className="report-section">
    <h2 className="report-section-heading">{heading}{sub && <> <span className="report-section-sub">{sub}</span></>}</h2>
    <p className="report-placeholder"><em>{msg('report-informed-pending')}</em></p>
  </div>;
}

/** The arguments in favour and against each featured statement, most supported first.
 *  Only a site admin's preview carries them so far (#598). */
function ArgumentMap({statements}: {statements: Statement[]}) {
  const msg = useMessage();
  const argued = statements.flatMap((statement) => {
    const args = statement.arguments ?? NO_ARGUMENTS;
    return args.for.length > 0 || args.against.length > 0 ? [{statement, args}] : [];
  });
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-argmap-heading')}</h2>
    {argued.length === 0
      ? <p className="report-placeholder"><em>{msg('report-argmap-placeholder')}</em></p>
      : argued.map(({statement, args}) => <div className="report-stmt-row" key={statement.featuredStatementId}>
        <p className="report-stmt-text">{statement.statement}</p>
        <div className="p6-args-panel">
          {([['pro', args.for], ['con', args.against]] as const)
            .filter(([, items]) => items.length > 0)
            .map(([side, items]) => <div className={`p6-args-side p6-args-side--${side}`} key={side}>
              <h3 className="p6-args-side-header">{side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</h3>
              {items.map((text, index) => <p className="p6-arg-item" key={index}>{text}</p>)}
            </div>)}
        </div>
      </div>)}
  </div>;
}

/** The two rounds side by side. In the final report each row has its shift and the rows are
 *  explained as sorted by it. A site admin's preview comes before the final report, where the
 *  shift is withheld: the shift column and the lines about it are left out, not shown empty. */
function RoundComparison({statements, floor, preview}: {statements: Statement[]; floor: number; preview: boolean}) {
  const msg = useMessage();
  const percentage = usePercentFormat();
  if (statements.length === 0) return null;
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-shift-heading')} <span className="report-section-sub">{msg('report-shift-sub')}</span></h2>
    {!preview && <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}><span dangerouslySetInnerHTML={richHtml(msg('report-shift-intro', `<a href="#methodology" class="report-anchor">${escapeHtml(msg('report-methodology-link'))}</a>`))} /> {msg('report-shift-sorted')}</p>}
    {/* Four columns do not fit a phone: the table scrolls in its own box, not the page. */}
    <div className="report-table-scroll">
    <table className="p6-results-table report-table" aria-label={msg('report-table-aria')}>
      <thead><tr>
        <th className="p6-col-stmt">{msg('report-col-statement')}</th>
        <th className="p6-col-phase">{msg('report-col-initial')}</th>
        <th className="p6-col-phase">{msg('report-col-informed')}</th>
        {!preview && <th className="p6-col-shift">{msg('report-col-shift')} <span className="report-col-note">{msg('report-col-shift-note')}</span></th>}
      </tr></thead>
      <tbody>{statements.map((statement) => <tr className="p6-results-row" key={statement.featuredStatementId}>
        <td className="p6-col-stmt">{statement.statement}</td>
        <td className="p6-col-phase">{statement.initial ? <LegacyVoteBar tally={statement.initial} floor={floor} /> : <span className="muted">—</span>}</td>
        <td className="p6-col-phase">{statement.informed && <LegacyVoteBar tally={statement.informed} floor={floor} />}</td>
        {!preview && <td className="p6-col-shift">{statement.agreementShift === null
          ? <span className="muted">—</span>
          : <span className={`p6-shift${statement.agreementShift > 0 ? ' p6-shift--up' : statement.agreementShift < 0 ? ' p6-shift--down' : ''}`}>{percentage(statement.agreementShift, {signed: true, digits: 0})}</span>}
        </td>}
      </tr>)}</tbody>
    </table>
    </div>
  </div>;
}

function OpinionGroups({groups, heading, preview}: {
  groups: Report['opinionGroups']; heading: string; preview: boolean;
}) {
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  const formatCount = useParticipantCountFormat();
  if (groups.length === 0) return null;
  return <div className="report-section">
    <h2 className="report-section-heading">{heading} <span className="report-section-sub">{msg('report-groups-sub', groups.length)}</span></h2>
    {!preview && <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-groups-intro')}</p>}
    {groups.map((group, groupIndex) => <div className="results-block" style={{marginBottom: '1rem'}} key={group.label}>
      <p className="results-group-heading">
        {msg('report-group-label', groupIndex + 1)}{' '}
        {group.belowFloor && <span className="muted">{msg('report-group-below-floor')}</span>}
        {group.memberCount !== null && <span className="muted" style={{fontWeight: 400, fontSize: 12}}>
          {typeof group.memberCount === 'number' ? msg('report-group-members', group.memberCount)
            : msg('results-participant-range', formatCount(group.memberCount))}
        </span>}
      </p>
      {group.positions.map((position, index) => <div className="results-row" key={`${position.choice}-${index}`}>
        <span className={`results-badge results-${position.choice}`}>{position.choice === 'agree' ? msg('report-badge-agree') : msg('report-badge-disagree')}</span>
        {position.percentage !== null && <span className="results-pct">{percentage(position.percentage)}</span>}
        <span className="results-text">{msg('conv-results-quoted', position.statement)}</span>
      </div>)}
    </div>)}
  </div>;
}

function ReportOpinionGroups({report}: {report: Report}) {
  const msg = useMessage();
  const preview = report.publication === 'preview';
  const initial = report.initialOpinionGroups ?? [];
  if (!initial.length && !report.opinionGroups.length) return null;
  return <>
    {preview && (initial.length > 0 || report.opinionGroups.length > 0) && <p className="muted" role="note">{msg('report-preview-group-sharing')}</p>}
    <OpinionGroups groups={initial} heading={msg('report-initial-groups-heading')} preview={preview} />
    <OpinionGroups groups={report.opinionGroups} heading={msg('report-groups-heading')} preview={preview} />
  </>;
}

/** The overall answers to the Explore round's meta statements (#322). The server sends
 *  them with the full view of the report only. */
function MetaStatements({report}: {report: Report}) {
  const msg = useMessage();
  const statements = report.metaStatements ?? [];
  if (statements.length === 0) return null;
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-meta-heading')}</h2>
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-meta-intro')}</p>
    {statements.map((item, index) => <div className="report-stmt-row" key={index}>
      <p className="report-stmt-text">{item.statement}</p>
      <LegacyVoteBar tally={item.tally} floor={report.dataAvailability.responseFloor} />
    </div>)}
  </div>;
}

const GROUP_CHOICES = ['agree', 'disagree', 'pass'] as const;

/** One count of a per-group table. The server decides what is shown: a small count and a
 *  count withheld to protect one arrive without a number. */
function GroupCell({cell, smallCountLimit}: {cell: GroupCell; smallCountLimit: number}) {
  const msg = useMessage();
  const locale = useLocale();
  const percentage = useReportedPercentFormat();
  if (cell.display === 'small') return <>{msg('results-count-under', formatCount(locale, smallCountLimit))}</>;
  if (cell.display === 'withheld' || (cell.count === null && cell.percentage === null)) return <span className="muted">{msg('report-meta-cell-withheld')}</span>;
  // Before the final report (a site admin's preview) a cell has a band and no count.
  if (cell.count === null) return <>{percentage(cell.percentage!)}</>;
  if (cell.percentage === null) return <>{formatCount(locale, cell.count)}</>;
  return <>{msg('report-meta-cell-count', formatCount(locale, cell.count), percentage(cell.percentage))}</>;
}

/** Answers to each meta statement per Explore opinion group (#322). Only organizers and
 *  site admins receive this block; for everyone else the server leaves it out. */
function MetaStatementsByGroup({report}: {report: Report}) {
  const msg = useMessage();
  const block = report.metaStatementsByGroup;
  if (!block) return null;
  const heading = <h2 className="report-section-heading">{msg('report-meta-by-group-heading')}</h2>;
  if (block.status === 'withheld') return <div className="report-section">
    {heading}
    <p className="muted">{msg('report-meta-by-group-withheld')}</p>
  </div>;
  return <div className="report-section">
    {heading}
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-meta-by-group-intro')}</p>
    {block.statements.map((item, index) => item.status === 'withheld'
      ? <div className="report-stmt-row" key={index}>
        <p className="report-stmt-text">{item.statement}</p>
        <p className="muted">{msg('report-meta-by-group-withheld')}</p>
      </div>
      : <table className="p6-results-table report-table" style={{marginBottom: '1.25rem'}} key={index}>
        <caption className="report-stmt-text" style={{textAlign: 'start'}}>{item.statement}</caption>
        <thead><tr>
          <td />
          <th scope="col">{msg('conv-vote-agree')}</th>
          <th scope="col">{msg('conv-vote-disagree')}</th>
          <th scope="col">{msg('conv-vote-pass')}</th>
        </tr></thead>
        <tbody>{item.groups.map((group, groupIndex) => <tr className="p6-results-row" key={groupIndex}>
          {/* Explore groups: the published report's other groups are the informed round's. */}
          <th scope="row">{msg('report-meta-group-label', groupIndex + 1)}</th>
          {GROUP_CHOICES.map((choice) => <td key={choice}><GroupCell cell={group[choice]} smallCountLimit={block.smallCountLimit} /></td>)}
        </tr>)}</tbody>
      </table>)}
  </div>;
}

/** A preview comes before the final report, so it states the rule for bands (the sentence
 *  the preliminary results use) and leaves out the shift column's explanation. */
function Methodology({informed, preview}: {informed: InformedRound; preview: boolean}) {
  const msg = useMessage();
  return <div className="report-section" id="methodology">
    <h2 className="report-section-heading">{msg('report-methodology-heading')}</h2>
    <h3 className="report-section-sub-heading">{msg('report-methodology-sources-heading')}</h3>
    <p className="muted" style={{fontSize: 13}}>{msg('report-methodology-aggregate-sources')}</p>
    <p className="muted" style={{fontSize: 13}}>{msg(preview ? 'conv-preliminary-methodology' : 'report-methodology-disclosure')}</p>
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-methodology-live-counts')}</p>
    {informed !== 'skipped' && <>
      {!preview && <>
        <h3 className="report-section-sub-heading">{msg('report-methodology-shift-heading')}</h3>
        <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}} dangerouslySetInnerHTML={richHtml(msg('report-methodology-shift-body'))} />
      </>}
      <h3 className="report-section-sub-heading">{msg('report-methodology-delta-heading')}</h3>
      <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-methodology-delta-body')}</p>
      <p className="report-placeholder" style={{fontSize: 13}}><em>{msg('report-methodology-delta-placeholder')}</em></p>
    </>}
    <h3 className="report-section-sub-heading">{msg('report-methodology-clustering-heading')}</h3>
    <p className="muted" style={{fontSize: 13}}>{msg('report-methodology-clustering-body')}</p>
  </div>;
}

function ResultsBody({report}: {report: Report}) {
  const msg = useMessage();
  if (!report.resultsAvailable) return <>
    {report.participation.matchedRounds != null && <ParticipationSummary report={report} />}
    <div className="landing-section"><p className="muted">{msg('report-no-results')}</p></div>
    <ReportOpinionGroups report={report} />
    <MetaStatements report={report} />
    <MetaStatementsByGroup report={report} />
  </>;
  // Before the informed opinion round, the results are the Explore round's and the
  // arguments (#598); the sections built on the informed round say it has not happened.
  const informed = informedRound(report);
  const preview = report.publication === 'preview';
  return <>
    <ParticipationSummary report={report} />
    <div className="report-section">
      <h2 className="report-section-heading">{msg('report-statements-heading')}</h2>
      <p className="report-placeholder"><em>{msg('report-statements-placeholder')}</em></p>
      {informed === 'included' && <p className="muted" style={{fontSize: 13}}>{msg('report-featured-count', report.statements.length)}</p>}
    </div>
    <ClearMajority statements={report.statements} floor={report.dataAvailability.responseFloor} publication={report.publication} />
    <InitialOpinions statements={report.statements} floor={report.dataAvailability.responseFloor} />
    <ArgumentMap statements={report.statements} />
    {informed === 'included' && report.dataAvailability.detailedCounts && <RoundComparison statements={report.statements} floor={report.dataAvailability.responseFloor} preview={preview} />}
    {informed === 'included' && report.dataAvailability.detailedCounts && <ResultsSupportLine statements={report.statements}
      personal={report.dataAvailability.personalLens} floor={report.dataAvailability.responseFloor} headingLevel={2} />}
    {informed === 'included' && <ResultsAnswerPairs report={report} headingLevel={2} />}
    {informed === 'included' && <ResultsAnswerChanges report={report} />}
    {informed === 'pending' && <InformedRoundPending heading={msg('report-shift-heading')} sub={msg('report-shift-sub')} />}
    <ReportOpinionGroups report={report} />
    {informed === 'pending' && <InformedRoundPending heading={msg('report-groups-heading')} />}
    {report.viewer.participating && report.opinionGroups.length > 0 && <div className="report-section report-section--explore">
      <h2 className="report-section-heading">{msg('report-landed-heading')}</h2>
      <p className="muted" style={{fontSize: 13}}>{msg('report-landed-body')}</p>
    </div>}
    <MetaStatements report={report} />
    <MetaStatementsByGroup report={report} />
    <Methodology informed={informed} preview={preview} />
  </>;
}

export function FinalReportLegacyPage({report}: {report: Report}) {
  const dates = useDateFormat();
  const msg: Message = useMessage();
  // A site admin's preview (never published) is marked on the page itself, so a
  // screenshot of it cannot pass for the published report.
  const preview = report.publication === 'preview';
  const exploreOnly = report.publication === 'final' && informedRound(report) === 'skipped';
  // A preview has the report's full shape, so it is read as the report is.
  const contextOutput = preview || report.publication === 'final' ? 'report' : 'preliminary-results';
  // The preview's tab title says it is a preview; the published report keeps the shell's.
  const shellTitle = preview ? {title: msg('output-doc-title', msg('report-subtitle-preview'), report.title)} : {};
  const locale = useLocale();
  // A preview is made from the rounds held so far, not in the Publish step (#598).
  const sources = (report.context.sources ?? []).map((phase) => phaseLabel(msg, phase));
  return <LegacyShell {...shellTitle} headerCrumb={<span className="header-crumb">
    <span className="header-crumb-sep">/</span>
    <span>{truncated(report.title, 40)}</span>
    <span className="header-crumb-sep">/</span>
    <span>{msg('report-crumb')}</span>
  </span>}>
    <div className="container" style={{maxWidth: 800}}>
      {preview && <p className="report-preview-banner" role="note" dangerouslySetInnerHTML={richHtml(msg('report-preview-banner'))} />}
      <p style={{marginBottom: '1.25rem'}}><InternalLink href={report.links.conversation} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}><span className="dir-glyph" aria-hidden="true">←</span> {report.title}</InternalLink></p>
      <div className="report-header">
        <div>
          <h1 className="report-title">{report.title}</h1>
          <p className="report-subtitle">{`${msg(preview ? 'report-subtitle-preview' : 'report-subtitle')}${report.closedAt ? ` ${msg('report-closed-suffix')} ${dates.date(report.closedAt)}` : ''}`}</p>
        </div>
        {preview
          ? <span className="report-badge report-badge--preview">{msg('report-badge-preview')}</span>
          : <span className="report-badge">{msg('report-badge-final')}</span>}
      </div>
      <div className="report-section output-context">
        <h2 className="report-section-heading">{msg('output-howto-heading')}</h2>
        <dl className="output-context-grid">
          {/* The server takes this context from the output definition: "report" once the
              consultation is closed, "preliminary-results" before. */}
          {preview
            ? sources.length > 0 && <div><dt>{msg('output-produced-from')}</dt><dd>{listOf(locale, sources)}</dd></div>
            : <div><dt>{msg('output-produced-from')}</dt><dd>{outputPhase(msg, contextOutput, report.context.phase)}</dd></div>}
          <div><dt>{msg('output-status-label')}</dt><dd>{msg(preview ? 'report-status-preview' : 'report-status-final')}</dd></div>
          <div><dt>{msg('output-method-label')}</dt><dd>{preview
            ? previewMethod(msg, report)
            : exploreOnly ? msg('report-method-final-explore')
            : outputMethod(msg, contextOutput, report.context.method)}</dd></div>
        </dl>
      </div>
      <PlaceholderSections />
      <ProcessTimeline report={report} />
      <ResultsBody report={report} />
      {report.viewer.revealState === 'open' && report.viewer.participating && <div className="reveal-callout" style={{marginTop: '2rem'}}>
        <p className="reveal-callout-text" dangerouslySetInnerHTML={richHtml(msg('reveal-callout-open-text', escapeHtml(report.viewer.pseudonym ?? '')))} />
        <InternalLink className="reveal-callout-link" href={report.links.identityReveal}>{msg('reveal-callout-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink>
      </div>}
    </div>
  </LegacyShell>;
}
