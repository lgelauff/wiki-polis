import {useEffect, useId, useLayoutEffect, useRef, useState} from 'react';

import type {components} from '../../api/schema';
import {checkStatementDraft} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {statementLength, StatementCounter} from './statement-length';
import {OpenTips, type WritingTipsState} from './writing-tips';

type Criterion = components['schemas']['ExploreState']['statementChecks'][number];
type Existing = components['schemas']['StatementCheckResponse']['data']['existing'];
export type Finding = {criterion: Criterion; suggestion: string | null; existing: Existing};

/** How long one check may take before it is left out (#559 scope comment: a check that
 *  fails or times out is dropped silently). */
export const CHECK_TIMEOUT_MS = 4000;

const MESSAGES: Record<Criterion, string> = {
  question: 'conv-check-question',
  framing: 'conv-check-framing',
  contact: 'conv-check-contact',
  topic: 'conv-check-topic',
  label: 'conv-check-label',
  'one-claim': 'conv-check-one-claim',
  neutral: 'conv-check-neutral',
  specific: 'conv-check-specific',
  title: 'conv-check-title',
  similar: 'conv-check-similar',
};

/** Runs every check the consultation offers, in parallel. When something was noticed, it
 *  holds the step's findings; when nothing was, there is no step and `run` says so, so the
 *  statement can go straight in (owner, 2026-12-15). `step` is null while drafting. */
export function useStatementChecks(slug: string, csrfToken: string, criteria: Criterion[], derivedFrom: number | null) {
  const [step, setStep] = useState<Finding[] | null>(null);
  const [running, setRunning] = useState(false);
  // One controller per Check: closing the box, or checking again, stops the calls still
  // out, so no draft keeps travelling for nothing. A timeout aborts too, but leaves the
  // controller current, so the answers that did arrive still count.
  const current = useRef<AbortController | null>(null);
  useEffect(() => () => {
    current.current?.abort();
    current.current = null;
  }, []);

  /** The findings, or null when a later run or the box closing replaced this one. */
  async function run(text: string): Promise<Finding[] | null> {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    setRunning(true);
    const timer = setTimeout(() => controller.abort(), CHECK_TIMEOUT_MS);
    const answers = await Promise.allSettled(criteria.map(
      (criterion) => checkStatementDraft(slug, criterion, text, derivedFrom, csrfToken, controller.signal),
    ));
    clearTimeout(timer);
    // A later Check, or the box closing, replaced or ended this one.
    if (current.current !== controller) return null;
    const findings: Finding[] = [];
    answers.forEach((answer, index) => {
      if (answer.status === 'fulfilled' && answer.value.noticed) {
        findings.push({criterion: criteria[index]!, suggestion: answer.value.suggestion, existing: answer.value.existing});
      }
    });
    setRunning(false);
    if (findings.length > 0) setStep(findings);
    return findings;
  }

  return {step, running, run, reset: () => setStep(null)};
}

/** Work on a separate copy. Only an explicit use replaces the main draft,
 *  and it always returns to drafting for another review before submission. */
function Suggestion({text, submitting, onUse}: {
  text: string; submitting: boolean; onUse: (suggestion: string) => void;
}) {
  const msg = useMessage();
  const id = useId();
  const [copy, setCopy] = useState(text);
  const [mode, setMode] = useState<'view' | 'editing' | 'dismissed'>('view');
  const dismissed = useRef<HTMLParagraphElement>(null);
  useEffect(() => { if (mode === 'dismissed') dismissed.current?.focus(); }, [mode]);
  if (mode === 'dismissed') {
    return <p className="muted" tabIndex={-1} ref={dismissed}>{msg('conv-check-dismissed')}</p>;
  }
  const length = statementLength(copy);
  return <div className="statement-check-suggestion">
    {mode === 'editing' ? <>
      <label htmlFor={id}>{msg('conv-check-edit-suggestion')}</label>
      <textarea id={id} dir="auto" className="v2-composer-textarea" value={copy} autoFocus
        readOnly={submitting} aria-invalid={length.invalid || undefined} aria-describedby={id + '-count'}
        onChange={event => setCopy(event.target.value)} />
      <StatementCounter id={id + '-count'} length={length} />
    </> : <p>{msg('conv-check-suggestion')} <q><bdi>{text}</bdi></q></p>}
    <div className="v2-composer-btns">
      <button type="button" className="btn-small btn-muted" disabled={submitting || !length.fits}
        onClick={() => onUse(copy)}>{msg('conv-check-use')}</button>
      {mode === 'view' && <button type="button" className="btn-small btn-muted" disabled={submitting}
        onClick={() => setMode('editing')}>{msg('conv-check-edit-suggestion')}</button>}
      <button type="button" className="btn-small btn-muted" disabled={submitting}
        onClick={() => setMode('dismissed')}>{msg('conv-check-decline')}</button>
    </div>
  </div>;
}

/** The step between drafting and submitting (#559 part a, owner B9-2, B9-3), shown only when
 *  a check noticed something (owner, 2026-12-15). Each finding is one short line above the
 *  buttons, with "Writing tips" after it, and no heading or box of its own (#711). One "Keep
 *  editing" / "Submit" pair; "Use this text" only where a check offers one. Advice only:
 *  Submit is always there. Focus goes to the findings, which are the one announcement: a
 *  group named by the finding lines themselves, so a screen reader reads them on focus. It
 *  draws no outline there, as nothing there is typed into. */
export function CheckStep({id, findings, submitting, tips, onUse, onEdit, onSubmit}: {
  id: string;
  findings: Finding[];
  submitting: boolean;
  tips: WritingTipsState | null;
  onUse: (suggestion: string) => void;
  onEdit: () => void;
  onSubmit: () => void;
}) {
  const msg = useMessage();
  const lines = useRef<HTMLDivElement>(null);
  const ids = useId();
  // Focus before the controls become interactive. A late effect could steal
  // focus back from the editor as the findings are being dismissed.
  useLayoutEffect(() => { lines.current?.focus(); }, []);
  return (
    <div id={id} className="statement-check statement-check--lines">
      <div ref={lines} tabIndex={-1} className="statement-check-findings" role="group"
        aria-labelledby={findings.map((finding) => `${ids}-${finding.criterion}`).join(' ')}>
        {findings.map((finding, index) => (
          <div key={finding.criterion} className="statement-check-finding">
            <span id={`${ids}-${finding.criterion}`}>
              {finding.existing ? <SimilarStatement existing={finding.existing} /> : msg(MESSAGES[finding.criterion])}
            </span>
            {index === findings.length - 1 && !finding.existing && tips && <>{' '}<OpenTips tips={tips} /></>}
            {finding.suggestion !== null && (
              <Suggestion text={finding.suggestion} submitting={submitting} onUse={onUse} />
            )}
          </div>
        ))}
      </div>
      <div className="v2-composer-btns">
        <button type="button" className="btn-small btn-muted" disabled={submitting} onClick={onEdit}>{msg('conv-check-edit')}</button>
        <button type="button" className="propose-submit-btn" disabled={submitting} onClick={onSubmit}>
          {msg('conv-composer-submit')}
        </button>
      </div>
    </div>
  );
}

/** A rewording far from its original (#469): asked about, never refused. Same shape as the
 *  Check step: a heading that takes the focus, the text left as typed above it, and the
 *  choices as buttons. "Submit as a new statement instead" only while a slot is free
 *  (owner B9-4). */
export function FarRewordingQuestion({id, submitting, canSubmitAsNew, onConfirm, onSubmitAsNew, onEdit}: {
  id: string;
  submitting: boolean;
  canSubmitAsNew: boolean;
  onConfirm: () => void;
  onSubmitAsNew: () => void;
  onEdit: () => void;
}) {
  const msg = useMessage();
  const ids = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { heading.current?.focus(); }, []);
  return (
    <section id={id} className="statement-check" aria-labelledby={`${ids}-heading`}>
      <h3 id={`${ids}-heading`} ref={heading} tabIndex={-1} className="statement-check-heading">
        {msg('conv-far-rewording-heading')}
      </h3>
      <p>{msg('conv-far-rewording-body')}</p>
      <div className="v2-composer-btns">
        <button type="button" className="btn-small btn-muted" disabled={submitting} onClick={onEdit}>{msg('conv-check-edit')}</button>
        {canSubmitAsNew && (
          <button type="button" className="btn-small btn-muted" disabled={submitting} onClick={onSubmitAsNew}>
            {msg('conv-far-rewording-as-new')}
          </button>
        )}
        <button type="button" className="propose-submit-btn" disabled={submitting} onClick={onConfirm}>
          {msg('conv-far-rewording-confirm')}
        </button>
      </div>
    </section>
  );
}

/** A similar statement already in the consultation (#561): said to be someone else's, its
 *  text quoted as it stands, approved or waiting alike (B9-7; owner, 2026-12-16). */
function SimilarStatement({existing}: {existing: NonNullable<Existing>}) {
  const msg = useMessage();
  return <>
    {msg('conv-check-similar')}
    <blockquote className="statement-check-existing"><bdi>{existing.text}</bdi></blockquote>
  </>;
}
