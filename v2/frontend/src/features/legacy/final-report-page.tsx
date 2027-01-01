import {downloadCsv} from '../../csv';
import {canDownloadStatements, statementCsv} from './report-statements';
import {PhaseSymbol} from './phase-symbol';
import {useEffect, useMemo, useRef, useState, type RefObject} from 'react';
import {flushSync} from 'react-dom';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {ReactNode} from 'react';
import type {components} from '../../api/schema';
import {regenerateResultsReport, resultsReportQuery, sessionQuery, withdrawResultsReportVersion} from '../../api/queries';
import {LegacyShell} from './legacy-shell';
import {InternalLink} from '../../internal-link';
import {useLocale, useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {useDateFormat} from '../../i18n/dates';
import {formatCount, useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {outputMethod, outputPhase, phaseLabel} from '../../i18n/server-labels';
import {listOf} from './conversation-read-pages';
import {GroupProfile} from './group-profile';
import {evenestPair, ResultsAnswerPairs} from './results-answer-tables';
import {smallCountLimit} from './report-flows';
import {ReportFamilies} from './report-families';
import {ResultsSupportLine} from './results-support-line';
import {OwnNumber} from './report-own-number';
import {ReportExplanation, useExpandOnPrint} from './report-explanation';
import {downloadFile, printReport, reportHtml, SNAPSHOT_OMIT} from './report-snapshot';
import {argued, byNumber, CorrectedNote, hasLandscape, informedRound, LegacyVoteBar, moderationNoteShown, ReadingGuide, ReportContents, ReportHighlights, ReportResponses, ReportTimeline, StatementLine, StatementNumber, TestMinimumsBanner} from './report-sections';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type ReasonDetail = components['schemas']['ReportReasonDetail'];
type GroupCell = components['schemas']['ResultsGroupCell'];
type InformedRound = NonNullable<Report['dataAvailability']['informedRound']>;

/** The method line of the report preview, chosen from the rounds the preview uses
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

/** Arguments shown per side before "more" (#729). */
const ARGUMENT_ROWS = 3;

function truncated(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

function ParticipationSummary({report}: {report: Report}) {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  const statements = report.moderation.excludedStatements ?? 0;
  return <>
    <h3 className="report-section-sub-heading">{msg('report-participation-heading')}</h3>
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
    {moderationNoteShown(report) && <p className="report-moderation-note muted" id="report-moderation">
      {msg('report-moderation-applied')} {msg('report-moderation-stmts', statements)}
    </p>}
    {!report.dataAvailability.detailedCounts && <p className="muted" style={{fontSize: 13, marginTop: '.5rem'}}>{msg('report-participation-unavailable')}</p>}
  </>;
}

/** A section that needs the informed opinion round, before that round has taken place. */
function InformedRoundPending({heading, sub}: {heading: string; sub?: string}) {
  const msg = useMessage();
  return <div className="report-section">
    <h2 className="report-section-heading">{heading}{sub && <> <span className="report-section-sub">{sub}</span></>}</h2>
    <p className="report-placeholder"><em>{msg('report-informed-pending')}</em></p>
  </div>;
}

/** The arguments in favour and against each featured statement, by statement number;
 *  on each side the most supported first, the top three open and the rest behind "more"
 *  (#729). The server sends them in the report preview and in the full final report;
 *  a published report without any leaves the section out. */
function argumentRows(report: Report) {
  return argued(report).map((statement, order) => ({statement, order})).sort(byNumber);
}

/** Reuse the published ranking. Neither the live tab nor a privileged preview is
 *  a source for the download. Never serialize a whole statement or its votes. */
export function publishedArguments(report: Report) {
  if (report.publication !== 'final' || report.notPublished) return [];
  return argumentRows(report).map(({statement}) => ({
    statement: statement.statement, for: statement.arguments!.for, against: statement.arguments!.against,
  }));
}

function ArgumentMap({report}: {report: Report}) {
  const msg = useMessage();
  const locale = useLocale();
  // The Arguments beta (#400): numbers from the reporting floor up, and whose a reason is.
  const beta = report.argumentsVersion === 'beta';
  const argument = (text: string, index: number, own: number | undefined, detail?: ReasonDetail) =>
    <p className="p6-arg-item" key={index}>
      {own === index && <><OwnNumber label={msg('report-own-argument')}>{formatCount(locale, index + 1)}</OwnNumber>{' '}</>}
      {detail ? <bdi>{text}</bdi> : text}
      {detail?.ticks != null && <span className="muted"> · {msg('report-reasons-ticks', detail.ticks)}</span>}
      {detail?.few && <span className="muted"> · {msg('report-reasons-ticks-few', smallCountLimit(report))}</span>}
      {detail?.byOrganizers && <span className="muted"> · {msg('report-families-seed')}</span>}
    </p>;
  const rows = argumentRows(report);
  if (rows.length === 0 && report.publication !== 'preview') return null;
  return <section className="report-section" aria-labelledby="report-arguments">
    <h2 className="report-section-heading" id="report-arguments">{msg('report-argmap-heading')} <PhaseSymbol phase="argument_mapping" /></h2>
    {rows.length === 0
      ? <p className="report-placeholder"><em>{msg('report-argmap-placeholder')}</em></p>
      : <>
        <p className="muted report-rule">{beta ? msg('report-reasons-intro') : msg('report-arguments-intro')}</p>
        {rows.map(({statement}) => <div className="report-stmt-row" key={statement.statementId}>
          <p className="report-stmt-text"><StatementNumber statement={statement} /><StatementLine statement={statement} /></p>
          <CorrectedNote statement={statement} />
          {statement.argumentDetails && <p className="muted">{statement.argumentDetails.tickedBy === null
            ? msg('report-reasons-few', report.dataAvailability.responseFloor)
            : msg('report-reasons-people', statement.argumentDetails.tickedBy)}</p>}
          <div className="p6-args-panel">
            {([['pro', statement.arguments!.for], ['con', statement.arguments!.against]] as const)
              .filter(([, items]) => items.length > 0)
              .map(([side, items]) => <div className={`p6-args-side p6-args-side--${side}`} key={side}>
                <h3 className="p6-args-side-header">{side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</h3>
                {items.slice(0, ARGUMENT_ROWS).map((text, index) =>
                  argument(text, index, statement.viewerArguments?.[side === 'pro' ? 'for' : 'against'],
                    statement.argumentDetails?.[side === 'pro' ? 'for' : 'against'][index]))}
                {items.length > ARGUMENT_ROWS && <details className="report-more">
                  <summary>{msg('report-hl-more', items.length - ARGUMENT_ROWS)}</summary>
                  {items.slice(ARGUMENT_ROWS).map((text, index) =>
                    argument(text, index + ARGUMENT_ROWS, statement.viewerArguments?.[side === 'pro' ? 'for' : 'against'],
                      statement.argumentDetails?.[side === 'pro' ? 'for' : 'against'][index + ARGUMENT_ROWS]))}
                </details>}
              </div>)}
          </div>
        </div>)}
      </>}
  </section>;
}

/** Opinion groups, inside the opinion landscape: marked experimental (#729). */
function OpinionGroups({groups, heading, preview, id}: {
  groups: Report['opinionGroups']; heading: string; preview: boolean; id?: string;
}) {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  if (groups.length === 0) return null;
  return <div>
    <h3 className="report-section-sub-heading" id={id}>{heading} <span className="report-tag">{msg('report-groups-experimental')}</span></h3>
    <p className="muted report-rule">{msg('report-groups-experimental-note')}</p>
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
      {!group.belowFloor && <GroupProfile positions={group.positions} />}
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
    <OpinionGroups groups={report.opinionGroups} heading={msg('report-groups-heading')} preview={preview} id="report-groups" />
  </>;
}

/** The opinion landscape (#729): two statements together, then the opinion groups. */
function ReportLandscape({report}: {report: Report}) {
  const msg = useMessage();
  const informed = informedRound(report);
  if (!hasLandscape(report)) return null;
  return <section className="report-section" aria-labelledby="report-landscape">
    <h2 className="report-section-heading" id="report-landscape">{msg('report-landscape-heading')}</h2>
    {report.resultsAvailable && informed === 'included' && <ResultsAnswerPairs report={report} headingLevel={3} landscape />}
    <ReportOpinionGroups report={report} />
    {informed === 'pending' && <>
      <h3 className="report-section-sub-heading">{msg('report-groups-heading')}</h3>
      <p className="report-placeholder"><em>{msg('report-informed-pending')}</em></p>
    </>}
  </section>;
}

/** The overall answers to the Explore round's meta statements (#322). The server sends
 *  them with the full view of the report only. */
function MetaStatements({report}: {report: Report}) {
  const msg = useMessage();
  const statements = report.metaStatements ?? [];
  if (statements.length === 0) return null;
  return <div className="report-section">
    <h2 className="report-section-heading">{msg('report-meta-heading')}</h2>
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-meta-excluded', statements.length)}</p>
    {statements.map((item, index) => <div className="report-stmt-row" key={index}>
      <p className="report-stmt-text"><StatementLine statement={{originalStatement: null, ...item}} /></p>
      <CorrectedNote statement={{originalStatement: null, ...item}} />
      <LegacyVoteBar tally={item.tally} floor={report.dataAvailability.responseFloor} />
    </div>)}
  </div>;
}

/** Columns in the bar's order: agree, no opinion, disagree. */
const GROUP_CHOICES = ['agree', 'pass', 'disagree'] as const;

/** One count of a per-group table. The server decides what is shown: a small count and a
 *  count withheld to protect one arrive without a number. */
function GroupCell({cell, smallCountLimit}: {cell: GroupCell; smallCountLimit: number}) {
  const msg = useMessage();
  const locale = useLocale();
  const percentage = useReportedPercentFormat();
  if (cell.display === 'small') return <>{msg('results-count-under', formatCount(locale, smallCountLimit))}</>;
  if (cell.display === 'withheld' || (cell.count === null && cell.percentage === null)) return <span className="muted">{msg('report-meta-cell-withheld')}</span>;
  // Before the final report (the report preview) a cell has a band and no count.
  if (cell.count === null) return <>{percentage(cell.percentage!)}</>;
  if (cell.percentage === null) return <>{formatCount(locale, cell.count)}</>;
  return <>{msg('report-meta-cell-count', formatCount(locale, cell.count), percentage(cell.percentage))}</>;
}

/** Answers to each meta statement per Explore opinion group (#322). Only organizers and
 *  site admins receive this block; for everyone else the server leaves it out. */
function MetaStatementsByGroup({report}: {report: Report}) {
  const msg = useMessage();
  const locale = useLocale();
  const block = report.metaStatementsByGroup;
  if (!block) return null;
  const heading = <h2 className="report-section-heading">{msg('report-meta-by-group-heading')}</h2>;
  if (block.status === 'withheld') return <div className="report-section">
    {heading}
    <p className="muted">{msg('report-meta-by-group-withheld')}</p>
  </div>;
  return <div className="report-section">
    {heading}
    <p className="muted report-rule">{msg('report-meta-by-group-intro')}</p>
    <ReportExplanation heading={msg('report-meta-privacy-heading')}>
      <p className="muted report-rule">{msg('report-meta-privacy-rule', msg('results-count-under', formatCount(locale, block.smallCountLimit)))}</p>
    </ReportExplanation>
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
          <th scope="col">{msg('report-col-no-opinion')}</th>
          <th scope="col">{msg('conv-vote-disagree')}</th>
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
function Methodology({informed, preview, floor, smallMove}: {informed: InformedRound; preview: boolean; floor: number; smallMove: number}) {
  const msg = useMessage();
  return <ReportExplanation id="methodology" heading={msg('report-methodology-heading')}>
    <h4 className="report-section-sub-heading">{msg('report-methodology-sources-heading')}</h4>
    <p className="muted" style={{fontSize: 13}}>{msg('report-methodology-aggregate-sources')}</p>
    <p className="muted" style={{fontSize: 13}}>{msg(preview ? 'conv-preliminary-methodology' : 'report-methodology-disclosure')}</p>
    <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-methodology-live-counts')}</p>
    {informed !== 'skipped' && <>
      {!preview && <>
        <h4 className="report-section-sub-heading">{msg('report-methodology-paired-heading')}</h4>
        <p className="muted" style={{fontSize: 13}}>{msg('report-methodology-paired-shift', floor)}</p>
        <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-methodology-paired-changed', smallMove)}</p>
      </>}
      <h4 className="report-section-sub-heading">{msg('report-methodology-delta-heading')}</h4>
      <p className="muted" style={{fontSize: 13, marginBottom: '1rem'}}>{msg('report-methodology-delta-body')}</p>
    </>}
    <h4 className="report-section-sub-heading">{msg('report-methodology-clustering-heading')}</h4>
    <p className="muted" style={{fontSize: 13}}>{msg('report-methodology-clustering-body')}</p>
  </ReportExplanation>;
}

/** The sections in their fixed order (#724): Highlights, Responses, then the parts later
 *  issues rebuild (arguments, opinion landscape, participant questions), as they are. */
function ResultsBody({report, printOnly}: {report: Report; printOnly: boolean}) {
  const msg = useMessage();
  if (!report.resultsAvailable) return <>
    <div className="landing-section"><p className="muted">{msg('report-no-results')}</p></div>
    <ReportLandscape report={report} />
    <MetaStatements report={report} />
    <MetaStatementsByGroup report={report} />
  </>;
  // Before the informed opinion round, the results are the Explore round's and the
  // arguments (#598); the sections built on the informed round say it has not happened.
  const informed = informedRound(report);
  const preview = report.publication === 'preview';
  return <>
    <p className="muted report-rule">{msg('report-response-floor', report.dataAvailability.responseFloor)}</p>
    <ReportHighlights report={report} />
    <ReportResponses report={report} />
    {informed === 'included' && report.dataAvailability.detailedCounts && <ResultsSupportLine statements={report.statements}
      personal={report.dataAvailability.personalLens} floor={report.dataAvailability.responseFloor} headingLevel={2} printOnly={printOnly} />}
    {informed === 'pending' && <InformedRoundPending heading={msg('report-shift-heading')} sub={msg('report-shift-sub')} />}
    <ReportFamilies report={report} />
    <ArgumentMap report={report} />
    <ReportLandscape report={report} />
    <MetaStatements report={report} />
    <MetaStatementsByGroup report={report} />
  </>;
}

/** The last section: the legend and examples, how the figures were counted, participation. */
function HowToRead({report}: {report: Report}) {
  const msg = useMessage();
  const locale = useLocale();
  const dates = useDateFormat();
  const preview = report.publication === 'preview';
  const informed = informedRound(report);
  const exploreOnly = report.publication === 'final' && informed === 'skipped';
  // A preview has the report's full shape, so it is read as the report is.
  const contextOutput = preview || report.publication === 'final' ? 'report' : 'preliminary-results';
  // A preview is made from the rounds held so far, not in the Publish step (#598).
  const sources = (report.context.sources ?? []).map((phase) => phaseLabel(msg, phase));
  return <section className="report-section" aria-labelledby="report-how-to-read">
    <h2 className="report-section-heading" id="report-how-to-read">{msg('report-howto-heading')}</h2>
    {report.resultsAvailable && <ReadingGuide report={report} />}
    <div className="output-context">
      <h3 className="report-section-sub-heading">{msg('report-counting-heading')}</h3>
      <dl className="output-context-grid">
        {/* The server takes this context from the output definition: "report" once the
            consultation is closed, "preliminary-results" before. */}
        {preview
          ? sources.length > 0 && <div><dt>{msg('output-produced-from')}</dt><dd>{listOf(locale, sources)}</dd></div>
          : <div><dt>{msg('output-produced-from')}</dt><dd>{outputPhase(msg, contextOutput, report.context.phase)}</dd></div>}
        {/* The published report gives the day it was published (Q61); the final report preview
            (#738) has not been published, so it keeps the preview's status. */}
        <div><dt>{msg('output-status-label')}</dt><dd>{preview || report.notPublished || !report.closedAt
          ? msg('report-status-preview')
          : msg('report-status-final', dates.date(report.regeneratedAt ?? report.closedAt))}</dd></div>
        <div><dt>{msg('output-method-label')}</dt><dd>{preview
          ? previewMethod(msg, report)
          : exploreOnly ? msg('report-method-final-explore')
          : outputMethod(msg, contextOutput, report.context.method)}</dd></div>
      </dl>
    </div>
    {report.resultsAvailable && <Methodology informed={informed} preview={preview} floor={report.dataAvailability.responseFloor} smallMove={smallCountLimit(report)} />}
    {(report.resultsAvailable || report.participation.matchedRounds != null) && <ParticipationSummary report={report} />}
    {report.publication === 'final' && !report.notPublished && report.moderation.excludedParticipants != null &&
      <p className="muted report-rule">{msg('report-moderation-parts', report.moderation.excludedParticipants)}</p>}
  </section>;
}

/** A site admin's "Regenerate report" (#759): rebuilds the stored report from today's
 *  data, after a confirmation. The server records it in the moderation log. */
function RegenerateReport({report}: {report: Report}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const regenerate = useMutation({
    mutationFn: () => regenerateResultsReport(report.slug, session.csrfToken),
    onSuccess: (data) => queryClient.setQueryData(resultsReportQuery(report.slug).queryKey, data),
  });
  return <>
    <button type="button" className="btn-small" disabled={regenerate.isPending}
      onClick={() => { if (globalThis.confirm(msg('report-regenerate-confirm'))) regenerate.mutate(); }}>
      {msg('report-regenerate')}
    </button>
    {regenerate.isError && <p className="error" role="alert">{msg('report-regenerate-failed')}</p>}
  </>;
}

/** The report as a reader who did not take part sees it: the reader's own answers and
 *  pseudonym left out, everything else of their view kept. The HTML file and the printout
 *  are made from it, so a saved or printed copy never shows how its reader answered (#327,
 *  owner N8). */
export function withoutOwnAnswers(report: Report): Report {
  return {
    ...report,
    dataAvailability: {...report.dataAvailability, ...cleared(report.dataAvailability, false)},
    // Every viewer* and personal* field of a statement, so a field added later is left
    // out too.
    statements: report.statements.map((statement) => ({...statement, ...cleared(statement, null)})),
    viewer: {participating: false, pseudonym: null, revealState: null},
    // Family wordings can carry authorship marks independently of the statement list.
    ...report.statementFamilies && {statementFamilies: {
      ...report.statementFamilies,
      list: report.statementFamilies.list.map((family) => ({
        ...family, wordings: family.wordings.map((wording) => ({...wording, ...cleared(wording, false)})),
      })),
    }},
    // The pair the table opens on is chosen among the statements the reader answered:
    // the copy opens on the pair a reader without own answers gets.
    ...report.answerPairs && {answerPairs: {...report.answerPairs, default: evenestPair(report.answerPairs)}},
  };
}

/** A field that holds the reader's own answers: viewer* or personal*. */
const OWN_FIELD = /^(viewer|personal)[A-Z]/;

/** The reader's own fields of `value`, each set to `empty`. */
function cleared<T extends object>(value: T, empty: null | false): Partial<T> {
  return Object.fromEntries(Object.keys(value).filter((key) => OWN_FIELD.test(key)).map((key) => [key, empty])) as Partial<T>;
}

/** The published report's own actions (#759): the HTML file and the browser's print view
 *  (its "Save as PDF" makes the PDF), and for a site admin, Regenerate. Left out of both.
 *  `unmarked` runs its action while the page shows the report without the reader's own
 *  answers (#327). */
function ReportActions({report, reportRef, anonymous, unmarked}: {
  report: Report; reportRef: RefObject<HTMLDivElement | null>; anonymous: boolean; unmarked: (action: () => void) => void;
}) {
  const msg = useMessage();
  const dates = useDateFormat();
  function download() {
    if (!reportRef.current) return;
    const note = msg('report-html-source', globalThis.location.href, dates.dateTime(new Date().toISOString()));
    let html = '';
    unmarked(() => { html = reportHtml(reportRef.current!, {title: report.title, note}); });
    downloadFile(html, `${report.slug}-report.html`, 'text/html;charset=utf-8');
  }
  const argumentMap = publishedArguments(report);
  return <div className="report-actions" {...{[SNAPSHOT_OMIT]: ''}}>
    {!anonymous && !report.version && <InternalLink href={`/c/${encodeURIComponent(report.slug)}/report?anon=1`}>
      {msg('report-anonymous')}
    </InternalLink>}
    {canDownloadStatements(report) && <button type="button" className="btn-small" onClick={() => {
      const file = statementCsv(report);
      if (file) downloadCsv(report.slug + '-statements.csv', file);
    }}>{msg('report-download-statements')}</button>}
    {argumentMap.length > 0 && <button type="button" className="btn-small" onClick={() =>
      downloadFile(JSON.stringify(argumentMap, null, 2), `${report.slug}-arguments.json`, 'application/json')
    }>{msg('report-arguments-download')}</button>}
    <button type="button" className="btn-small" onClick={download}>{msg('report-download-html')}</button>
    {report.links.pdf && <InternalLink className="btn-small" href={report.links.pdf} download>
      {msg('report-download-pdf')}
    </InternalLink>}
    <button type="button" className="btn-small" onClick={() => reportRef.current && unmarked(() => printReport(reportRef.current!))}>{msg('report-print-pdf')}</button>
    {report.links.regenerate && !report.version && <RegenerateReport report={report} />}
    {/* A report still computed live (#759): site admins can regenerate it; organizers are
        told a site admin can (owner, B4). */}
    {report.frozen === false && (report.links.regenerate || report.organizes) && <p className="muted" style={{fontSize: 13}}>
      {msg(report.links.regenerate ? 'report-live-note' : 'report-live-note-organizer')}
    </p>}
    {(report.earlierVersions ?? []).length > 0 && <EarlierVersions report={report} />}
  </div>;
}

/** The archive (#766): the earlier versions, newest first, each opening
 *  on this page, where it can be saved as HTML. */
function EarlierVersions({report}: {report: Report}) {
  const msg = useMessage();
  const dates = useDateFormat();
  return <div className="report-versions">
    <p className="muted">{msg('report-versions-heading')}</p>
    <ul>{report.earlierVersions!.map((version) => <li key={version.id}>
      <InternalLink id={`report-version-${version.id}`} href={version.link}>{dates.dateTime(version.builtAt)}</InternalLink>
      {version.withdrawn && <span className="muted"> · {msg('report-version-withdrawn')}</span>}
      {version.withdraw && <> <WithdrawVersion slug={report.slug} id={version.id} date={dates.dateTime(version.builtAt)} /></>}
    </li>)}</ul>
  </div>;
}

/** A site admin's "Withdraw this version", after a confirmation: there is no undo. */
function WithdrawVersion({slug, id, date}: {slug: string; id: number; date: string}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const withdraw = useMutation({
    mutationFn: () => withdrawResultsReportVersion(slug, id, session.csrfToken),
    onSuccess: (data) => queryClient.setQueryData(resultsReportQuery(slug).queryKey, data),
  });
  return <>
    <button type="button" className="btn-small" disabled={withdraw.isPending} aria-describedby={`report-version-${id}`}
      onClick={() => { if (globalThis.confirm(msg('report-version-withdraw-confirm', date))) withdraw.mutate(); }}>
      {msg('report-version-withdraw')}
    </button>
    {withdraw.isError && <p className="error" role="alert">{msg('report-version-withdraw-failed')}</p>}
  </>;
}

/** The shared page, saved HTML and publication PDF. The PDF supplies no reader controls. */
export function ReportDocument({report, children, printOnly = false}: {report: Report; children?: ReactNode; printOnly?: boolean}) {
  const dates = useDateFormat();
  const msg = useMessage();
  const preview = report.publication === 'preview';
  const subtitle = msg(preview ? 'report-subtitle-preview' : 'report-subtitle');
  return <>
    <div className="report-header">
      <div>
        <h1 className="report-title">{report.title}</h1>
        <p className="report-subtitle">{report.closedAt
          ? msg('report-subtitle-closed', subtitle, dates.date(report.closedAt))
          : subtitle}</p>
      </div>
      {preview
        ? <span className="report-badge report-badge--preview">{msg('report-badge-preview')}</span>
        : <span className="report-badge">{msg('report-badge-final')}</span>}
    </div>
    {children}
    <ReportTimeline report={report} />
    {report.argumentsVersion === 'beta' && <p className="muted report-rule">{msg('report-reasons-trial')}</p>}
    <ReportContents report={report} />
    <ResultsBody report={report} printOnly={printOnly} />
    <HowToRead report={report} />
  </>;
}

export function FinalReportLegacyPage({report: served, previewControls, anonymous = false}: {report: Report; previewControls?: ReactNode; anonymous?: boolean}) {
  const dates = useDateFormat();
  const msg: Message = useMessage();
  // While the file is made, the page shows the report without the reader's own answers
  // (#327), and is drawn back right after.
  const [plain, setPlain] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);
  const report = useMemo(() => plain ? withoutOwnAnswers(served) : served, [plain, served]);
  function unmarked(action: () => void) {
    flushSync(() => setPlain(true));
    try {
      action();
    } finally {
      flushSync(() => setPlain(false));
    }
  }
  // The browser's own print command goes around the Print button: the printout is made
  // without the reader's own answers all the same.
  useEffect(() => {
    // The reveal callout is left out of the printout; focus on its link would drop to the
    // page, so it goes back to the link once the callout is back.
    let focused: Element | null = null;
    const before = () => {
      focused = document.activeElement;
      flushSync(() => setPlain(true));
    };
    const after = () => {
      flushSync(() => setPlain(false));
      if (focused && !focused.isConnected) {
        reportRef.current?.querySelector<HTMLElement>('.reveal-callout-link')?.focus();
      }
      focused = null;
    };
    globalThis.addEventListener('beforeprint', before);
    globalThis.addEventListener('afterprint', after);
    return () => {
      globalThis.removeEventListener('beforeprint', before);
      globalThis.removeEventListener('afterprint', after);
    };
  }, []);
  // The report preview (never published) is marked on the page itself, so a
  // screenshot of it cannot pass for the published report.
  const preview = report.publication === 'preview';
  // The published report, not a preview of it: the one that is stored and can be saved.
  const published = report.publication === 'final' && !report.notPublished;
  // The tab title names the report, and says when it is only a preview.
  const subtitle = msg(preview ? 'report-subtitle-preview' : 'report-subtitle');
  useExpandOnPrint(reportRef);
  return <LegacyShell title={msg('output-doc-title', subtitle, report.title)} hideIdentity={anonymous} headerCrumb={<span className="header-crumb">
    <span className="header-crumb-sep">/</span>
    <span>{truncated(report.title, 40)}</span>
    <span className="header-crumb-sep">/</span>
    <span>{msg('report-crumb')}</span>
  </span>}>
    <div className="container report-page" style={{maxWidth: 800}} ref={reportRef}>
      {previewControls}
      <TestMinimumsBanner lowered={report.dataAvailability.lowerMinimums} />
      {/* The final report preview (#738) is the published report's page with this banner only. */}
      {(preview || report.notPublished) && <p className="report-preview-banner" role="note" dangerouslySetInnerHTML={richHtml(msg('report-preview-banner'))} />}
      {/* An archived version (#766): marked on the page and in its HTML file. */}
      {report.version && !report.version.current && <p className="report-preview-banner" role="note">{msg('report-version-banner', dates.dateTime(report.version.builtAt))}</p>}
      <p style={{marginBottom: '1.25rem'}} {...{[SNAPSHOT_OMIT]: ''}}><InternalLink href={report.links.conversation} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}><span className="dir-glyph" aria-hidden="true">←</span> {report.title}</InternalLink></p>
      <ReportDocument report={report}>
        {published && <ReportActions report={served} reportRef={reportRef} anonymous={anonymous} unmarked={unmarked} />}
        {published && report.viewer.participating && !anonymous &&
          <p className="muted report-rule">{msg('report-own-note')}</p>}
      </ReportDocument>
      {report.viewer.revealState === 'open' && report.viewer.participating && <div className="reveal-callout" style={{marginTop: '2rem'}}>
        <p className="reveal-callout-text" dangerouslySetInnerHTML={richHtml(msg('reveal-callout-open-text', escapeHtml(report.viewer.pseudonym ?? '')))} />
        <InternalLink className="reveal-callout-link" href={report.links.identityReveal}>{msg('reveal-callout-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink>
      </div>}
    </div>
  </LegacyShell>;
}
