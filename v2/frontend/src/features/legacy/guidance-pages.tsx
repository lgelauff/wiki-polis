import type {ReactNode} from 'react';

import {useMessage} from '../../i18n/messages';
import {richHtml} from '../../i18n/rich-html';
import {ArgumentCard, ArgumentColumn, ArgumentPanel, StatementCard} from './consultation-cards';
import {ConductLink} from './conduct-link';
import {LegacyShell} from './legacy-shell';
export {HelpPage} from './help-page';

function WritingGuide({title, crumb, heading, intro, rules, checklist, examples, closing, children}: {
  title: string;
  crumb: string;
  heading: string;
  intro: string;
  rules?: ReactNode;
  checklist: string[];
  examples: ReactNode;
  closing: string;
  children: ReactNode;
}) {
  const msg = useMessage();
  return (
    <LegacyShell crumb={crumb} title={`${title} - Proto`}>
      <div className="container" style={{maxWidth: 760}}>
        <div className="landing-section">
          <h1 style={{fontSize: 28, fontWeight: 600, color: 'var(--ink)', lineHeight: 1.2, margin: '0 0 12px'}}>{heading}</h1>
          <p className="muted">{intro}</p>
        </div>
        {rules}
        <div className="landing-section">
          <h2>{msg('guidance-checklist')}</h2>
          <ul className="accept-summary-list">
            {checklist.map((line, index) => <li key={index} dangerouslySetInnerHTML={richHtml(line)} />)}
          </ul>
        </div>
        <div className="landing-section">
          <h2>{msg('guidance-examples')}</h2>
          {examples}
        </div>
        <div className="landing-section">
          <h2>{closing}</h2>
          <p className="muted">{children}</p>
        </div>
      </div>
    </LegacyShell>
  );
}

export function StatementGuidancePage() {
  const msg = useMessage();
  return (
    <WritingGuide
      title={msg('guidance-statement-doc-title')}
      crumb={msg('guidance-statement-crumb')}
      heading={msg('guidance-statement-heading')}
      intro={msg('guidance-statement-intro')}
      checklist={[
        msg('guidance-statement-check-one-claim'),
        msg('guidance-statement-check-neutral'),
        msg('guidance-statement-check-specific'),
        msg('guidance-statement-check-statement'),
      ]}
      examples={<>
        <StatementCard text={msg('guidance-example-statement')} />
        <p className="muted">{msg('guidance-example-one-claim')}</p>
        <p><strong>{msg('guidance-statement-split-label')}</strong></p>
        <p className="muted">{msg('guidance-statement-split-body')}</p>
        <p><strong>{msg('guidance-statement-questions-label')}</strong></p>
        <p className="muted">{msg('guidance-statement-questions-body')}</p>
      </>}
      closing={msg('guidance-statement-pass-heading')}
    >
      {msg('guidance-statement-pass-body')}
    </WritingGuide>
  );
}

export function ArgumentGuidancePage() {
  const msg = useMessage();
  return (
    <WritingGuide
      title={msg('guidance-argument-doc-title')}
      crumb={msg('guidance-argument-crumb')}
      heading={msg('guidance-argument-heading')}
      intro={msg('guidance-argument-intro')}
      rules={<div className="landing-section">
        <h2>{msg('guidance-argument-how-heading')}</h2>
        <ul className="accept-summary-list">
          <li>{msg('guidance-argument-how-featured')}</li>
          <li>{msg('guidance-argument-how-one-each')}</li>
          <li>{msg('guidance-argument-how-prioritise')}</li>
        </ul>
      </div>}
      checklist={[
        msg('guidance-argument-check-direction'),
        msg('guidance-argument-check-reason'),
        msg('guidance-argument-check-one-point'),
        msg('guidance-argument-check-specific'),
        msg('guidance-argument-check-claim'),
      ]}
      examples={<>
        <ArgumentPanel
          text={msg('guidance-example-statement')}
          pro={<ArgumentColumn side="pro" count={2}>
            <ArgumentCard side="pro" body={msg('guidance-example-walks')} />
            <ArgumentCard side="pro" body={msg('guidance-example-litter')} />
          </ArgumentColumn>}
          con={<ArgumentColumn side="con" count={1}>
            <ArgumentCard side="con" body={msg('guidance-example-exercise')} />
          </ArgumentColumn>}
        />
        <p><strong>{msg('guidance-argument-weak-label')}</strong></p>
        <p className="muted">{msg('guidance-argument-weak-body')}</p>
        <p><strong>{msg('guidance-argument-strong-label')}</strong></p>
        <p className="muted">{msg('guidance-argument-strong-body')}</p>
      </>}
      closing={msg('guidance-argument-moderation-heading')}
    >
      {msg('guidance-argument-moderation-body')}{' '}<ConductLink />
    </WritingGuide>
  );
}
