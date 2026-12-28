import {useRef} from 'react';
import {useQuery} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {resultsReportQuery} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {PhaseSymbol} from './phase-symbol';
import {ReportExplanation, useExpandOnPrint} from './report-explanation';
import {ResultsAnswerPairs} from './results-answer-tables';
import {ResultsSupportLine} from './results-support-line';
import {rankClearMajority, rankOpinionStatements, voteBarWidths} from './statement-rankings';
import {ClearMajorityMark, useClearMajorityRule} from './clear-majority-mark';
import {TestMinimumsBanner} from './report-sections';

type Statement = components['schemas']['ResultsStatement'];
type Tally = components['schemas']['VoteTally'];

// Only ranked rows reach this bar, and the ranking skips tallies the server withheld (#233).
// Before the final report the percentages are bands; the bar is drawn from their middles.
// Segments run agree, no opinion, disagree, the order of the label.
function VoteBar({tally, msg}: {tally: Tally; msg: Message}) {
  const {percentages} = tally;
  const percentage = useReportedPercentFormat();
  if (!percentages) return null;
  const widths = voteBarWidths(percentages);
  const title = msg('report-bar-title', percentage(percentages.agree), percentage(percentages.disagree), percentage(percentages.pass));
  return <>
    <div className="p6-vote-bar" title={title}>
      <div className="p6-bar-agree" style={{width: `${widths.agree}%`}} />
      <div className="p6-bar-pass" style={{width: `${widths.pass}%`}} />
      <div className="p6-bar-disagree" style={{width: `${widths.disagree}%`}} />
    </div>
    <span className="p6-bar-label">{msg('report-bar-shares-no-count', percentage(percentages.agree), percentage(percentages.disagree), percentage(percentages.pass))}</span>
  </>;
}

// No "Yours" line in these rows: a participant's own answers are on the support line
// below (#229).
function OpinionRows({statements, msg, marked = false}: {statements: Statement[]; msg: Message; marked?: boolean}) {
  return statements.map((statement) => statement.informed && <div className="report-stmt-row" key={statement.statementId}>
    <p className="report-stmt-text">{statement.statement}{marked && <ClearMajorityMark statement={statement} />}</p>
    <VoteBar tally={statement.informed} msg={msg} />
  </div>);
}

export function LegacyPreliminaryResultsPanel({slug}: {slug: string}) {
  const msg = useMessage();
  // The direct workspace tab must recheck access even if a previous reader's
  // report is cached. The canonical report route supplies its own checked copy.
  const view = useQuery(resultsReportQuery(slug));
  if (view.isError) {
    const code = view.error instanceof ApiContractError ? view.error.code : null;
    return <p role="alert">{code === 'forbidden' ? msg('results-join-required')
      : code === 'conflict' ? msg('results-not-open') : msg('errorpage-500-title')}</p>;
  }
  if (view.isPending || view.fetchStatus !== 'idle') return <p role="status">{msg('common-loading')}</p>;
  return <PreliminaryResults data={view.data} />;
}

/** The participant panel and the site admin's preview differ only in how they load data. */
export function PreliminaryResults({data}: {data: components['schemas']['ResultsReport']}) {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  const panel = useRef<HTMLDivElement>(null);
  useExpandOnPrint(panel);
  const {divisive} = rankOpinionStatements(data.statements, 'informed');
  const clearMajority = rankClearMajority(data.statements);
  const clearMajorityRule = useClearMajorityRule(data.publication);
  const hasRankedResults = clearMajority.length > 0 || divisive.length > 0;
  // Responses exist but every statement is still below the floor: say so, not "no votes".
  const allBelowFloor = data.statements.some((statement) => statement.informed?.belowFloor);
  return <div ref={panel} className="landing-section results-section">
    <TestMinimumsBanner lowered={data.dataAvailability.lowerMinimums} />
    <div className="results-block p6-results-block">
      <div className="p6-results-header">
        {/* Preliminary results cover only the informed round (#568, #727). */}
        <p className="results-label">{msg('conv-tab-preliminary')} <PhaseSymbol phase="informed_voting" /></p>
        {data.publication === 'preliminary' && <span className="p6-results-badge p6-results-badge--preliminary">{msg('conv-p6-badge-prelim')}</span>}
        {data.participation.informedRound !== null && <span className="muted" style={{fontSize: 12}}>{typeof data.participation.informedRound === 'number'
          ? msg('conv-participant-count', data.participation.informedRound)
          : msg('results-participant-range', formatCount(data.participation.informedRound))}</span>}
      </div>
      <p className="muted report-rule">
        {msg('conv-preliminary-results-intro')}{' '}
        {hasRankedResults && msg('report-response-floor', data.dataAvailability.responseFloor)}
      </p>
      {!data.dataAvailability.detailedCounts ? (
        <p className="muted" style={{fontSize: 13}}>{msg('conv-p6-counts-unavailable')}</p>
      ) : !hasRankedResults ? (
        <p className="muted" style={{fontSize: 13}}>{allBelowFloor
          ? msg('results-tally-few', data.dataAvailability.responseFloor)
          : msg('conv-preliminary-no-votes')}</p>
      ) : (
        <>
          <ReportExplanation heading={msg('report-methodology-heading')}>
            <p className="muted report-rule">{msg('conv-preliminary-methodology')}</p>
          </ReportExplanation>
          {clearMajority.length > 0 && <section className="report-section">
            <h3 className="report-section-sub-heading">{msg('report-clear-majority')}</h3>
            <p className="muted" style={{fontSize: 13, marginBottom: '.75rem'}}>{clearMajorityRule}</p>
            {(['for', 'against'] as const).map((side) => {
              const rows = clearMajority.filter((statement) => statement.clearMajority!.side === side);
              return rows.length > 0 && <div key={side}>
                <h4 className="report-section-sub-heading">{side === 'for'
                  ? msg('report-clear-majority-agree-heading')
                  : msg('report-clear-majority-disagree-heading')}</h4>
                <OpinionRows statements={rows} msg={msg} marked />
              </div>;
            })}
          </section>}
          {divisive.length > 0 && <section className="report-section">
            <h3 className="report-section-sub-heading">{msg('report-most-divisive')}</h3>
            <p className="muted" style={{fontSize: 13, marginBottom: '.75rem'}}>{msg('report-divisive-intro')}</p>
            <OpinionRows statements={divisive} msg={msg} />
          </section>}
          <ResultsSupportLine statements={data.statements} personal={data.dataAvailability.personalLens}
            floor={data.dataAvailability.responseFloor} headingLevel={3} />
          <ResultsAnswerPairs report={data} headingLevel={3} />
        </>
      )}
    </div>
  </div>;
}
