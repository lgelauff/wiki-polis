import type {HTMLAttributes, ReactNode} from 'react';

import {useMessage} from '../../i18n/messages';

/** Shared by the live workspace and the writing guides. Only the workspace
 * supplies controls, event handlers and per-participant state. */
export function StatementCard({text, isMeta = false, flag, children}: {
  text: string;
  isMeta?: boolean;
  flag?: ReactNode;
  children?: ReactNode;
}) {
  const msg = useMessage();
  return (
    <div className="statement-card" id="statement-card">
      {flag}
      <div className="statement-card-header">
        <span className="stmt-meta-left"><span className="stmt-dot" /><span className="stmt-meta-label">{isMeta ? msg('meta-statement-label') : msg('conv-vote-statement-label')}</span></span>
        <span className="stmt-meta-right" id="stmt-right-label">{msg('conv-vote-private')}</span>
      </div>
      {isMeta && <p id="statement-meta-prompt" className="statement-meta-prompt">{msg('conv-vote-meta-prompt')}</p>}
      <p id="statement-text" className="statement-text">{text}</p>
      {children}
    </div>
  );
}

export const sideCopy = {
  pro: {sign: '+', className: 'for'},
  con: {sign: '−', className: 'against'},
} as const;
type Side = keyof typeof sideCopy;

export function ArgumentPanel({text, flag, steps, headerProps, pro, con, className = '', children, ...props}: {
  text: string;
  flag?: ReactNode;
  steps?: ReactNode;
  headerProps?: HTMLAttributes<HTMLDivElement>;
  pro: ReactNode;
  con: ReactNode;
} & HTMLAttributes<HTMLDivElement>) {
  const msg = useMessage();
  return (
    <div className={`at-panel arg-block ${className}`.trim()} {...props}>
      <div className="at-head" {...headerProps}>
        <div className="at-head-main">
          {flag}
          <div className="at-featured-label" aria-hidden="true"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="m12 2 3 7 7 .5-5.5 4.5 2 7-6.5-4-6.5 4 2-7L2 9.5 9 9z" /></svg>{msg('conv-arg-featured-label')}</div>
          <p className="at-stmt" id={props.id && `${props.id}-statement`}>{text}</p>
        </div>
        {steps}
      </div>
      <div className="at-cols">
        {pro}
        <div className="at-rule" aria-hidden="true" />
        {con}
      </div>
      {children}
    </div>
  );
}

export function ArgumentColumn({side, count, children}: {side: Side; count?: number; children: ReactNode}) {
  const msg = useMessage();
  const copy = sideCopy[side];
  return (
    <div className={`at-col at-col--${copy.className}`}>
      <div className="at-col-head">
        <span className="at-col-sign" aria-hidden="true">{copy.sign}</span>
        <span className="at-col-label">{side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</span>
        {count !== undefined && <span className="at-col-count">{count}</span>}
      </div>
      {children}
    </div>
  );
}

export function ArgumentCard({side, body, pick, children, ...props}: {
  side: Side;
  body: string;
  pick?: ReactNode;
} & HTMLAttributes<HTMLDivElement>) {
  return (
    <div className="at-card argument-card" data-side={side} {...props}>
      {pick}
      <div className="at-card-body argument-body">
        <p className="at-card-text argument-text">{body}</p>
        {children}
      </div>
    </div>
  );
}
