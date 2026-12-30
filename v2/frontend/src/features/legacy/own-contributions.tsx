import {RecognitionControls} from './recognition';
import {useQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {ownContributionsQuery, sessionQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {phaseLabel} from '../../i18n/server-labels';
import {InternalLink} from '../../internal-link';
import {maintenanceCopy} from '../../maintenance';

type Counts = components['schemas']['ContributionCounts'];
type Consultation = components['schemas']['OwnContributionsResponse']['data']['consultations'][number];

// A milestone reflects the current count. No times, streaks or persistent awards.
const milestones = {
  reactions: [1, 10, 25, 50, 100],
  statements: [1, 3, 5],
  arguments: [5, 10, 20],
} satisfies Record<keyof Counts, number[]>;

function total(consultations: Consultation[]): Counts {
  return consultations.reduce<Counts>((sum, {counts}) => ({
    reactions: sum.reactions === null || counts.reactions === null ? null : sum.reactions + counts.reactions,
    statements: sum.statements + counts.statements,
    arguments: sum.arguments + counts.arguments,
  }), {reactions: 0, statements: 0, arguments: 0});
}

function ContributionCounts({counts}: {counts: Counts}) {
  const msg = useMessage();
  function metric(kind: keyof Counts, label: string) {
    const value = counts[kind];
    const reached = value === null ? [] : milestones[kind].filter((n) => value >= n);
    return <div>
      <dt>{label}</dt>
      <dd>{value === null ? <span className="muted">{msg('home-contrib-unavailable')}</span> : <strong>{value}</strong>}</dd>
      {reached.length > 0 && <dd>
        <ul className="home-milestones" aria-label={msg('home-contrib-milestones', label)}>
          {reached.map((n) => <li key={n}><span aria-hidden="true">✓ </span>{n}</li>)}
        </ul>
      </dd>}
    </div>;
  }
  return <dl className="home-contribution-counts">
    {metric('reactions', msg('home-contrib-reactions'))}
    {metric('statements', msg('home-contrib-statements'))}
    {metric('arguments', msg('home-contrib-arguments'))}
  </dl>;
}

export function OwnContributions() {
  const msg = useMessage();
  const view = useQuery(ownContributionsQuery());
  // Someone else may have signed in from another tab: ask on every return to this one. The
  // lane is keyed on the account, so a change closes this view.
  useQuery({...sessionQuery(), refetchOnWindowFocus: 'always'});
  const retry = <button type="button" className="btn-small btn-muted"
    onClick={() => void view.refetch()}>{msg('conv-review-retry')}</button>;
  // Never display data from before this visit or after a failure. A refresh keeps the view, with
  // its open controls and focus.
  if (view.isPending || !view.isFetchedAfterMount || (view.isError && view.isFetching)) return <p role="status">{msg('common-loading')}</p>;
  if (view.isError) return <p role="alert">
    {maintenanceCopy(msg, view.error) ?? msg('home-contrib-error')} {retry}
  </p>;
  const {consultations} = view.data;
  if (!consultations.length) return <p className="home-empty">{msg('home-empty-none-joined')}</p>;
  const counts = total(consultations);
  return <section className="home-contributions" aria-labelledby="own-contributions">
    <h2 id="own-contributions">{msg('about-contrib-heading')}</h2>
    <p>{msg('home-contrib-private')}</p>
    <p className="muted">{msg('home-contrib-counting')}</p>
    {counts.reactions === null && <p role="status">{msg('home-contrib-incomplete')} {retry}</p>}
    <section className="home-contribution-total" aria-labelledby="contribution-total">
      <h3 id="contribution-total">{msg('home-contrib-total')}</h3>
      <ContributionCounts counts={counts} />
    </section>
    {consultations.map((item) => <article key={item.href}>
      <h3><InternalLink href={item.href}><bdi>{item.title}</bdi></InternalLink></h3>
      <div className="conv-chips">
        {item.phases.map((phase) => <span className="conv-chip" key={phase}>{phaseLabel(msg, phase)}</span>)}
        {item.paused && <span className="conv-chip">{msg('home-card-badge-paused')}</span>}
      </div>
      {item.statementFeatured && <p><span aria-hidden="true">✓ </span>{msg('home-contrib-featured')}</p>}
      {item.recognitionSlug && <RecognitionControls slug={item.recognitionSlug} />}
      <ContributionCounts counts={item.counts} />
    </article>)}
  </section>;
}
