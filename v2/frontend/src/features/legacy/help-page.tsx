import {useMessage, type Message} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {ConductLink} from './conduct-link';
import {LegacyShell} from './legacy-shell';

function topics(msg: Message) {
  return {
    participation: {
      title: msg('guidance-help-participation'),
      paragraphs: [
        msg('guidance-help-participation-1'),
        msg('guidance-help-participation-2'),
        msg('guidance-help-participation-3'),
      ],
    },
    phases: {
      title: msg('guidance-help-phases'),
      paragraphs: [
        msg('guidance-help-phases-1'),
        msg('guidance-help-phases-2'),
        msg('guidance-help-phases-3'),
        msg('guidance-help-phases-4'),
      ],
    },
    reports: {
      title: msg('guidance-help-reports'),
      paragraphs: [
        msg('guidance-help-reports-1'),
        msg('guidance-help-reports-2'),
        msg('guidance-help-reports-3'),
      ],
    },
    organizing: {
      title: msg('guidance-help-organizing'),
      paragraphs: [
        msg('guidance-help-organizing-1'),
        msg('guidance-help-organizing-2'),
        msg('guidance-help-organizing-3'),
      ],
    },
    moderating: {
      title: msg('guidance-help-moderating'),
      paragraphs: [
        msg('guidance-help-moderating-1'),
        msg('guidance-help-moderating-2'),
      ],
    },
  };
}

type Topic = keyof ReturnType<typeof topics>;

function ExampleReport() {
  const msg = useMessage();
  return <>
    <section className="landing-section">
      <h2>{msg('guidance-help-example')}</h2>
      <p>{msg('guidance-help-example-body')}</p>
      <table className="help-example">
        <caption>{msg('guidance-help-example-evidence')}</caption>
        <thead><tr>
          <th scope="col">{msg('guidance-help-example-statement')}</th>
          <th scope="col">{msg('home-phase-explore')}</th>
          <th scope="col">{msg('home-phase-informed-vote')}</th>
        </tr></thead>
        <tbody>
          <tr><th scope="row">{msg('guidance-help-example-desk')}</th><td>80%</td><td>85%</td></tr>
          <tr><th scope="row">{msg('guidance-help-example-training')}</th><td>45%</td><td>35%</td></tr>
        </tbody>
      </table>
      <p>{msg('guidance-help-example-arguments')}</p>
      <p>{msg('guidance-help-example-outcome')}</p>
    </section>
    <section className="landing-section">
      <h2>{msg('guidance-help-case')}</h2>
      <p>{msg('guidance-help-case-body')}</p>
    </section>
  </>;
}

export function HelpPage({topic}: {topic?: Topic}) {
  const msg = useMessage();
  const pages = topics(msg);
  const page = topic && pages[topic];
  const index = msg('guidance-help-index');
  const title = page?.title ?? index;
  const link = (slug: Topic) => <li><InternalLink href={`/help/${slug}`}>{pages[slug].title}</InternalLink></li>;
  return <LegacyShell title={`${title} - Proto`} crumb={title}>
    <div className="container" style={{maxWidth: 760}}>
      {page && <InternalLink href="/help">{index}</InternalLink>}
      <h1>{title}</h1>
      {page ? <>
        {page.paragraphs.map((paragraph, i) => <p className="landing-section" key={i}>{paragraph}</p>)}
        {topic === 'reports' && <ExampleReport />}
        {(topic === 'participation' || topic === 'phases' || topic === 'organizing') &&
          <p><InternalLink href="/help/reports">{pages.reports.title}</InternalLink></p>}
        {topic === 'participation' && <InternalLink href="/demo">{msg('fork-demo-title')}</InternalLink>}
        {topic === 'moderating' && <ConductLink />}
        {topic === 'organizing' && <InternalLink href="/help/statements">{msg('guidance-statement-heading')}</InternalLink>}
      </> : <>
        <section className="landing-section">
          <h2>{msg('guidance-help-participants')}</h2>
          <ul className="accept-summary-list">
            {link('participation')}
            {link('phases')}
            <li><InternalLink href="/help/statements">{msg('guidance-statement-heading')}</InternalLink></li>
            <li><InternalLink href="/help/arguments">{msg('guidance-argument-heading')}</InternalLink></li>
            {link('reports')}
          </ul>
        </section>
        <section className="landing-section">
          <h2>{msg('guidance-help-staff')}</h2>
          <ul className="accept-summary-list">
            {link('organizing')}
            {link('moderating')}
          </ul>
        </section>
      </>}
    </div>
  </LegacyShell>;
}
