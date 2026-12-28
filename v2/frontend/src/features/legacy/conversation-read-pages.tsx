import {downloadFile} from './report-snapshot';
import {PhaseSymbol} from './phase-symbol';
import {useParticipantCountFormat} from '../../i18n/numbers';
import {useSuspenseQuery} from '@tanstack/react-query';
import {useParams} from 'react-router-dom';

import type {components} from '../../api/schema';
import {
  conversationAboutQuery,
  conversationOutputQuery,
  moderationLogQuery,
  sessionQuery,
} from '../../api/queries';
import {LegacyIntermediateResultsPanel} from './intermediate-results-panel';
import {LegacyShell} from './legacy-shell';
import {ResultsAccessBoundary} from '../results/results-access-boundary';
import {InternalLink} from '../../internal-link';
import {intlLocale, useDateFormat} from '../../i18n/dates';
import {useLocale, useMessage} from '../../i18n/messages';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {moderationAction, moderationScope, outputLabel, outputMethod, outputPending, outputPhase, outputStatus, phaseLabel} from '../../i18n/server-labels';
import {displayStatementNumber} from '../../statement-number';

type OutputKey = components['schemas']['ConversationOutputDetail']['key'];

function requiredParam(name: string, value: string | undefined): string {
  if (!value) throw new Error(`Missing route parameter: ${name}`);
  return value;
}

function outputKey(value: string | undefined): OutputKey {
  const key = requiredParam('outputKey', value);
  if (!['initial-clustering', 'argument-map', 'preliminary-results', 'report', 'dataset'].includes(key)) {
    throw new Error(`Unknown output: ${key}`);
  }
  return key as OutputKey;
}

function truncated(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

/** A short list in the reader's language, e.g. "Explore, Arguments". The `unit` type joins
 *  without a trailing "and", which suits a list of concurrent phases. */
function listFormatter(locale: string) {
  const options = {type: 'unit', style: 'short'} as const;
  try {
    return new Intl.ListFormat(intlLocale(locale), options);
  } catch {
    return new Intl.ListFormat('en-GB', options);
  }
}

export function listOf(locale: string, items: string[]): string {
  return listFormatter(locale).format(items);
}

/** Chooses the plural form of a statistic's unit when its value is unknown. 100 takes the
 *  general plural form in the languages that have more than two forms, where 2 would pick a
 *  dual or "few" form. */
const UNKNOWN_COUNT = 100;

export function ConversationAboutLegacyPage() {
  const msg = useMessage();
  const locale = useLocale();
  const dates = useDateFormat();
  const slug = requiredParam('slug', useParams().slug);
  const {data} = useSuspenseQuery(conversationAboutQuery(slug));
  const transition = data.scheduledTransition;

  return (
    <LegacyShell
      headerMode={data.space === 'demo' ? 'conversation-demo' : 'conversation-real'}
      title={msg('about-doc-title', data.title)}
      headerCrumb={(
        <nav className="header-crumb" aria-label={msg('conv-crumb-aria')}>
          <span className="header-crumb-sep">/</span>
          <InternalLink href={`/c/${data.slug}`}>{truncated(data.title, 32)}</InternalLink>
          <span className="header-crumb-sep">/</span>
          <span>{msg('conv-crumb-about')}</span>
        </nav>
      )}
    >
      <div className="container">
        <p className="muted" style={{fontFamily: 'var(--mono)', fontSize: 11, textTransform: 'uppercase', letterSpacing: '.08em', marginBottom: '.5rem'}}>{msg('about-eyebrow')}</p>
        <h1>{msg('about-heading', data.title)}</h1>

        {data.descriptionHtml && <div className="intro-text" style={{marginTop: '1rem'}} dangerouslySetInnerHTML={{__html: data.descriptionHtml}} />}
        {data.outroHtml && <div className="outro-text" style={{marginTop: '1rem'}} dangerouslySetInnerHTML={{__html: data.outroHtml}} />}

        <div className="landing-section" style={{marginTop: '1.5rem'}}>
          <h2 className="section-heading">{msg('about-status-heading')}</h2>
          <p><strong>{msg('about-status-label')}</strong> {data.status === 'archived' ? msg('about-status-closed') : data.status === 'paused' ? msg('about-status-paused') : msg('about-status-open')}</p>
          <p><strong>{msg('about-phase-label', data.phases.length)}</strong> {listFormatter(locale)
            .formatToParts(data.phases.map(phase => phase.key)).map((part, index) => {
              if (part.type === 'literal') return part.value;
              const phase = data.phases.find(item => item.key === part.value)!;
              return <span key={index}><PhaseSymbol phase={phase.key} decorative />{phaseLabel(msg, phase.key, phase.label)}</span>;
            })}</p>
          {transition && (
            <p dangerouslySetInnerHTML={richHtml(msg('conv-scheduled-transition',
              escapeHtml(phaseLabel(msg, transition.target, transition.targetLabel)),
              `<time datetime="${escapeHtml(transition.at)}" title="${escapeHtml(msg('conv-scheduled-tz-title'))}">${escapeHtml(dates.dateTime(transition.at))}</time>`))} />
          )}
          {data.pseudonym && <p><strong>{msg('about-pseudonym-label')}</strong> <code>{data.pseudonym}</code></p>}
        </div>

        {data.statistics && <div className="landing-section" style={{marginTop: '1rem'}}>
          <h2 className="section-heading">{msg('about-stats-heading')}</h2>
          <div className="stat-row" style={{display: 'flex', gap: '2rem', flexWrap: 'wrap'}}>
            {/* The unit follows the number's plural form. */}
            <AboutStatistic value={data.statistics.participants} label={data.statistics.informedParticipants === undefined
              ? msg('about-stat-participants', typeof data.statistics.participants === 'number' ? data.statistics.participants : UNKNOWN_COUNT)
              : msg('about-stat-explore-participants')} />
            {data.statistics.informedParticipants !== undefined && <AboutStatistic value={data.statistics.informedParticipants} label={msg('about-stat-informed-participants')} />}
            {data.statistics.statementVotes !== undefined && <AboutStatistic value={data.statistics.statementVotes} label={msg('about-stat-statement-votes', data.statistics.statementVotes ?? UNKNOWN_COUNT)} />}
            {data.statistics.statements !== undefined && <AboutStatistic value={data.statistics.statements} label={msg('about-stat-statements', data.statistics.statements ?? UNKNOWN_COUNT)} />}
            {data.statistics.arguments !== undefined && <AboutStatistic value={data.statistics.arguments} label={msg('about-stat-arguments', data.statistics.arguments ?? UNKNOWN_COUNT)} />}
            {data.statistics.argumentContributors !== undefined && <AboutStatistic value={data.statistics.argumentContributors} label={msg('about-stat-argument-contributors', typeof data.statistics.argumentContributors === 'number' ? data.statistics.argumentContributors : UNKNOWN_COUNT)} />}
          </div>
          {data.statistics.participants === null && <p className="muted" style={{fontSize: 12, marginTop: '.8rem'}}>{msg('about-stats-unavailable')}</p>}
        </div>}

        {data.personal && (
          <div className="landing-section" style={{marginTop: '1rem'}}>
            <h2 className="section-heading">{msg('about-contrib-heading')}</h2>
            <ul>
              <li>{msg('about-contrib-suggested', data.personal.statementsSuggested)}</li>
              <li>{data.personal.statementVotesAvailable
                ? msg('about-contrib-votes', data.personal.statementVotes ?? 0)
                : msg('about-contrib-votes-unavailable')}</li>
              <li>{msg('about-contrib-arguments-added', data.personal.argumentsAdded)}</li>
              <li>{msg('about-contrib-arguments-rated', data.personal.argumentsRated)}</li>
            </ul>
          </div>
        )}

        <div className="landing-section" style={{marginTop: '1rem'}}>
          <h2 className="section-heading">{msg('about-outputs-heading')}</h2>
          <ul>
            {data.outputs.map((output) => <li key={output.key}>
              {output.ready && output.href
                ? <InternalLink href={output.href}>{outputLabel(msg, output.key, output.label)}</InternalLink>
                : <span className="muted">{withNodes(msg('about-output-pending', nodeSlot(0)), <span style={{color: 'var(--ink)'}}>{outputLabel(msg, output.key, output.label)}</span>)}</span>}
            </li>)}
          </ul>
        </div>

        <p style={{marginTop: '1.25rem'}}>
          {data.moderation && <>
            <InternalLink href={data.moderation.href}>{data.moderation.eventCount ? msg('about-modlog-link-count', data.moderation.eventCount) : msg('conv-moderation-log')}</InternalLink>
            {' · '}
          </>}
          <InternalLink href={`/c/${data.slug}`}>{msg('about-return')}</InternalLink>
        </p>
      </div>
    </LegacyShell>
  );
}

function AboutStatistic({value, label}: {value: components['schemas']['ReportedParticipantCount']; label: string}) {
  const msg = useMessage();
  const format = useParticipantCountFormat();
  return <span><strong>{value === null ? <><span aria-hidden="true">—</span><span className="sr-only">{msg('about-stat-unknown')}</span></> : format(value)}</strong><br /><span className="muted">{label}</span></span>;
}

type LogEvent = components['schemas']['ModerationLogEvent'];

function logNumber(event: LogEvent) {
  if (event.statementId !== null) return displayStatementNumber(event.statementId);
  return event.argumentId ?? null;
}

function LogText({event}: {event: LogEvent}) {
  const msg = useMessage();
  const text = event.statementText ?? event.argumentText;
  if (text) return <bdi className="modlog-statement-text">{text}</bdi>;
  if (event.statementCount !== null) return msg('modlog-statement-count', event.statementCount);
  if (logNumber(event) === null || event.action === 'StatementCorrected') return null;
  return <span className="muted">{msg('modlog-statement-text-hidden')}</span>;
}

/** The log is refused like the results (403 before joining): say so instead of a blank page. */
export function ModerationLogPage() {
  const slug = requiredParam('slug', useParams().slug);
  return <ResultsAccessBoundary slug={slug}><ModerationLog slug={slug} /></ResultsAccessBoundary>;
}

function ModerationLog({slug}: {slug: string}) {
  const msg = useMessage();
  const dates = useDateFormat();
  const {data} = useSuspenseQuery(moderationLogQuery(slug));

  return (
    <LegacyShell
      title={msg('modlog-doc-title', data.title)}
      headerCrumb={(
        <nav className="header-crumb" aria-label={msg('conv-crumb-aria')}>
          <span className="header-crumb-sep">/</span>
          <InternalLink href={`/c/${data.slug}/moderation-log`}>{msg('conv-moderation-log')}</InternalLink>
        </nav>
      )}
    >
      <div className="container">
        <h1>{msg('modlog-heading', data.title)}</h1>
        <p className="muted" style={{fontSize: 13, marginBottom: '1.5rem'}}>{msg('modlog-intro')}</p>

        {data.events.length > 0 ? (
          <table className="admin-table">
            <thead><tr>{!data.anonymized && <th>{msg('modlog-th-when')}</th>}<th>{msg('modlog-th-action')}</th><th>{data.anonymized ? msg('modlog-th-participant') : msg('modlog-th-pseudonym')}</th><th>{msg('modlog-th-statement-number')}</th><th>{data.events.some((event) => event.argumentId != null) ? msg('modlog-th-content') : msg('modlog-th-statement')}</th><th>{msg('modlog-th-scope')}</th><th>{msg('modlog-th-moderator')}</th></tr></thead>
            <tbody>
              {data.events.map((event, index) => (
                <tr key={`${event.occurredAt}-${event.pseudonym}-${event.statementId}-${index}`}>
                  {!data.anonymized && <td className="muted">{event.occurredAt && <time dateTime={event.occurredAt}>{dates.dateTime(event.occurredAt)}</time>}</td>}
                  <td>{moderationAction(msg, event.action)}</td>
                  {/* Only ban rows identify a participant. Never name an author here. */}
                  <td>{event.action !== 'Banned' && event.action !== 'Unbanned' ? null : data.anonymized
                    ? msg('modlog-participant') : event.pseudonym ?? <span className="muted">{msg('modlog-unknown')}</span>}</td>
                  <td>{logNumber(event)}</td>
                  <td><LogText event={event} /></td>
                  <td>{moderationScope(msg, event.scope)}</td>
                  <td>{event.actor ?? <span className="muted">{event.actorKind === 'site_admin' ? msg('modlog-actor-site-admin') : msg('modlog-unknown')}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted">{msg('modlog-empty')}</p>
        )}
      </div>
    </LegacyShell>
  );
}

export function ConversationOutputPage() {
  const params = useParams();
  const slug = requiredParam('slug', params.slug);
  const key = outputKey(params.outputKey);
  return <ResultsAccessBoundary slug={slug} key={slug + '/' + key} conflict="join">
    <ConversationOutput slug={slug} outputKey={key} />
  </ResultsAccessBoundary>;
}

function ConversationOutput({slug, outputKey}: {slug: string; outputKey: OutputKey}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(conversationOutputQuery(slug, outputKey));
  const {data: session} = useSuspenseQuery(sessionQuery());
  const output = data.output;

  // The detail endpoint returns 409 when the reader has not joined. Once
  // admitted, a 409 fetching results means the round has closed meanwhile.
  return <ResultsAccessBoundary slug={slug} conflict="intermediate">
    <LegacyShell
      title={msg('output-doc-title', outputLabel(msg, output.key, output.label), data.title)}
      headerCrumb={(
        <nav className="header-crumb" aria-label={msg('conv-crumb-aria')}>
          <span className="header-crumb-sep">/</span>
          <span>{truncated(data.title, 40)}</span>
          <span className="header-crumb-sep">/</span>
          <span>{outputLabel(msg, output.key, output.label)}</span>
        </nav>
      )}
    >
      <div className="container" style={{maxWidth: 800}}>
        <p style={{marginBottom: '1.25rem'}}>
          <InternalLink href={`/c/${data.slug}`} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>
            <span className="dir-glyph" aria-hidden="true">←</span> {data.title}
          </InternalLink>
        </p>

        <div className="output-page-header">
          <div>
            <p className="results-label">{msg('output-eyebrow', outputPhase(msg, output.key, output.phase))}</p>
            <h1 className="report-title">{outputLabel(msg, output.key, output.label)}</h1>
          </div>
          <span className="report-badge">{outputStatus(msg, output.status)}</span>
        </div>

        <div className="report-section output-context">
          <h2 className="report-section-heading">{msg('output-howto-heading')}</h2>
          <dl className="output-context-grid">
            <div><dt>{msg('output-produced-from')}</dt><dd>{outputPhase(msg, output.key, output.phase)}</dd></div>
            <div><dt>{msg('output-status-label')}</dt><dd className="output-status-value">{output.ready ? outputStatus(msg, output.status) : msg('output-status-pending', outputStatus(msg, output.status))}</dd></div>
            <div><dt>{msg('output-method-label')}</dt><dd>{outputMethod(msg, output.key, output.method)}</dd></div>
          </dl>
        </div>

        <div className="report-section">
          <OutputBody slug={data.slug} output={output} csrfToken={session.csrfToken} />
        </div>
      </div>
    </LegacyShell>
  </ResultsAccessBoundary>;
}

function OutputBody({slug, output, csrfToken}: {
  csrfToken: string;
  slug: string;
  output: components['schemas']['ConversationOutputDetail'];
}) {
  const msg = useMessage();
  if (output.key === 'initial-clustering') {
    const heading = msg('output-initial-clustering-heading');
    return output.ready ? <LegacyIntermediateResultsPanel slug={slug} heading={heading} csrfToken={csrfToken} /> : <>
      <h2 className="report-section-heading">{heading}</h2>
      <p className="report-placeholder"><em>{outputPending(msg, output.key, output.pending)}</em></p>
    </>;
  }
  if (output.key === 'argument-map') return <>
    <h2 className="report-section-heading">{msg('output-argument-map-heading')}</h2>
    {output.argumentReport ? (
      <p><InternalLink href={output.argumentReport}>{msg('output-report-label')}</InternalLink></p>
    ) : output.argumentMap ? <>
      {output.argumentMap.length > 0 ? <>
        <p>{msg('report-arguments-intro')}</p>
        <button type="button" className="btn-small" onClick={() =>
          downloadFile(JSON.stringify(output.argumentMap, null, 2), `${slug}-arguments.json`, 'application/json')
        }>{msg('report-arguments-download')}</button>
        {output.argumentMap.map((item, index) => <section key={index}>
          <h3>{item.statement}</h3>
          {(['for', 'against'] as const).map((side) => item[side].length > 0 && <div key={side}>
            <h4>{msg(side === 'for' ? 'conv-arg-col-for' : 'conv-arg-col-against')}</h4>
            <ol>{item[side].map((argument, i) => <li key={i}>{argument}</li>)}</ol>
          </div>)}
        </section>)}
      </> : <p>{msg('output-argument-map-empty')}</p>}
    </> : <>
      <p className="muted">{msg('output-argument-map-body')}</p>
      <p><InternalLink href={`/c/${slug}#tab-arguments`}>{msg('output-argument-map-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></p>
    </>}
  </>;
  if (output.key === 'preliminary-results') return <>
    <h2 className="report-section-heading">{msg('output-preliminary-heading')}</h2>
    <p className="muted">{msg('output-preliminary-body')}</p>
    <p><InternalLink href={`/c/${slug}#tab-p6-results`}>{msg('output-preliminary-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></p>
  </>;
  if (output.key === 'dataset') return <>
    <h2 className="report-section-heading">{msg('output-dataset-heading')}</h2>
    <p className="muted">{msg('output-dataset-body')}</p>
    <p className="report-placeholder"><em>{msg('output-dataset-note')}</em></p>
  </>;
  return <>
    <h2 className="report-section-heading">{msg('output-tbd-heading')}</h2>
    <p className="muted">{outputPending(msg, output.key, output.pending)}</p>
  </>;
}
