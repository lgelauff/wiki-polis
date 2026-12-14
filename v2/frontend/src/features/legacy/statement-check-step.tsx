import {useEffect, useId, useRef, useState} from 'react';

import type {components} from '../../api/schema';
import {checkStatementDraft} from '../../api/queries';
import {useMessage} from '../../i18n/messages';

type Criterion = components['schemas']['ExploreState']['statementChecks'][number];
export type Finding = {criterion: Criterion; suggestion: string | null};

/** How long one check may take before it is left out (#559 scope comment: a check that
 *  fails or times out is dropped silently). */
export const CHECK_TIMEOUT_MS = 4000;

const MESSAGES: Record<Criterion, string> = {
  question: 'conv-check-question',
  label: 'conv-check-label',
  'one-claim': 'conv-check-one-claim',
  neutral: 'conv-check-neutral',
  specific: 'conv-check-specific',
  title: 'conv-check-title',
};

/** Runs every check the consultation offers, in parallel, and holds the step's findings
 *  once all have answered or timed out. `step` is null while the participant is drafting. */
export function useStatementChecks(slug: string, csrfToken: string, criteria: Criterion[]) {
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

  async function run(text: string) {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    setRunning(true);
    const timer = setTimeout(() => controller.abort(), CHECK_TIMEOUT_MS);
    const answers = await Promise.allSettled(criteria.map(
      (criterion) => checkStatementDraft(slug, criterion, text, csrfToken, controller.signal),
    ));
    clearTimeout(timer);
    // A later Check, or the box closing, replaced or ended this one.
    if (current.current !== controller) return;
    const findings: Finding[] = [];
    answers.forEach((answer, index) => {
      if (answer.status === 'fulfilled' && answer.value.noticed) {
        findings.push({criterion: criteria[index]!, suggestion: answer.value.suggestion});
      }
    });
    setRunning(false);
    setStep(findings);
  }

  return {step, running, run, reset: () => setStep(null)};
}

/** The step between drafting and submitting (#559 part a, owner B9-2, B9-3). It shows even
 *  when nothing was noticed. One "Keep editing" / "Submit" pair; "Use this text" only where
 *  a check offers one. Advice only: Submit is always there. Focus goes to its heading, which
 *  is the one announcement. */
export function CheckStep({id, findings, submitting, onUse, onEdit, onSubmit}: {
  id: string;
  findings: Finding[];
  submitting: boolean;
  onUse: (suggestion: string) => void;
  onEdit: () => void;
  onSubmit: () => void;
}) {
  const msg = useMessage();
  const ids = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  return (
    <section id={id} className="statement-check" aria-labelledby={`${ids}-heading`}>
      <h3 id={`${ids}-heading`} ref={heading} tabIndex={-1} className="statement-check-heading">
        {msg('conv-check-heading')}
      </h3>
      {findings.length === 0 ? <p>{msg('conv-check-nothing')}</p> : (
        <ul className="statement-check-list">
          {findings.map((finding) => (
            <li key={finding.criterion}>
              {msg(MESSAGES[finding.criterion])}
              {finding.suggestion !== null && <>
                <p className="statement-check-suggestion">
                  {msg('conv-check-suggestion')} <q><bdi>{finding.suggestion}</bdi></q>
                </p>
                <button type="button" className="btn-small btn-muted"
                  onClick={() => onUse(finding.suggestion!)}>{msg('conv-check-use')}</button>
              </>}
            </li>
          ))}
        </ul>
      )}
      <div className="v2-composer-btns">
        <button type="button" className="btn-small btn-muted" onClick={onEdit}>{msg('conv-check-edit')}</button>
        <button type="button" className="propose-submit-btn" disabled={submitting} onClick={onSubmit}>
          {msg('conv-composer-submit')}
        </button>
      </div>
    </section>
  );
}
