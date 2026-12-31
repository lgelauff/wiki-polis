import {useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {intermediateResultsQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {useParticipantCountFormat, useReportedPercentFormat} from '../../i18n/numbers';
import {PackComparisons} from './explore-packs';
import {GroupProfile} from './group-profile';
import {richHtml} from '../../i18n/rich-html';
import {TestMinimumsBanner} from './report-sections';

type Position = components['schemas']['IntermediateResultPosition'];

function ResultRow({position}: {position: Position}) {
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  return <div className="results-row">
    <span className={`results-badge results-${position.choice}`}>{position.choice === 'agree' ? msg('conv-badge-agree') : msg('conv-badge-disagree')}</span>
    <span className="results-pct">{percentage(position.percentage)}</span>
    <span className="results-text">{msg('conv-results-quoted', position.statement)}</span>
  </div>;
}

export function LegacyIntermediateResultsPanel({slug, csrfToken, heading}: {
  slug: string; csrfToken: string; heading?: string;
}) {
  const msg = useMessage();
  const formatCount = useParticipantCountFormat();
  const {data} = useSuspenseQuery(intermediateResultsQuery(slug));
  return <div className="landing-section results-section">
    <TestMinimumsBanner lowered={data.lowerMinimums} />
    <h2>{heading ?? msg('conv-results-heading')}{data.participantCount !== null && <>{' '}<span className="muted" style={{fontSize: 13, fontWeight: 400, marginLeft: '.75rem'}}>{typeof data.participantCount === 'number'
          ? msg('conv-participant-count', data.participantCount)
          : msg('results-participant-range', formatCount(data.participantCount))}</span></>}</h2>
    {data.packs && data.packs.length > 0 && <PackComparisons key={slug} slug={slug} csrfToken={csrfToken} numbers={data.packs} />}
    {data.state === 'ready' ? <>
      <p className="muted" style={{fontSize: 13}}>{msg('conv-intermediate-methodology')}</p>
      {data.smallSample && <div className="notice-low-n" dangerouslySetInnerHTML={richHtml(msg('results-small-sample-notice'))} />}
      {data.consensus.length > 0 && <div className="results-block">
        <p className="results-label">{msg('conv-consensus-label')}</p>
        {data.consensus.map((position, index) => <ResultRow position={position} key={`${position.choice}-${index}`} />)}
      </div>}
      {data.breakingPoints.length > 0 && <div className="results-block">
        <p className="results-label">{msg('conv-breaking-points')}</p>
        {data.breakingPoints.map((point, index) => <p className="results-text" key={index}>
          {msg('conv-opposing-responses', point.statement,
            msg('report-group-label', point.agreeGroup), msg('report-group-label', point.disagreeGroup))}
        </p>)}
      </div>}
      {data.groups.length > 0 && <div className="results-block">
        <p className="results-label">{msg('conv-groups-found', data.groups.length)}</p>
        <p className="muted">{msg('report-groups-intro')} {msg('report-groups-experimental-note')}</p>
        {/* The server labels groups "Group 1", "Group 2" by position; the number is what
            carries meaning, so the label is rebuilt from it in the reader's language. */}
        {data.groups.map((group, groupIndex) => <div key={group.label}>
          <p className="results-group-heading">{msg('report-group-label', groupIndex + 1)}</p>
          <GroupProfile positions={group.positions} />
        </div>)}
      </div>}
    </> : <p className="muted">{msg('conv-results-unavailable')}</p>}
  </div>;
}
