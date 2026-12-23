import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';

import {useDateFormat} from '../../i18n/dates';
import {useMessage, type Message} from '../../i18n/messages';
import {richHtml} from '../../i18n/rich-html';

type RevealState = 'pending' | 'open' | 'revealed' | 'expired';
/** `fromParticipationEnd`: linking opens when participation ends and closes `windowDays`
 *  after publication (#770). `waitAfterPublication`: consultations published before that. */
export type RevealKind = 'waitAfterPublication' | 'fromParticipationEnd';

/** The time left until `value`, as a message; null once it has passed. */
function countdown(msg: Message, value: string) {
  const milliseconds = Date.parse(value) - Date.now();
  if (!(milliseconds > 0)) return null;
  const seconds = Math.floor(milliseconds / 1000);
  const pad = (part: number) => String(part).padStart(2, '0');
  return msg('reveal-tl-countdown', Math.floor(seconds / 86400), `${pad(Math.floor(seconds % 86400 / 3600))}:${pad(Math.floor(seconds % 3600 / 60))}:${pad(seconds % 60)}`);
}

/** The countdown is a styled element inside a sentence. It is passed in empty and its text is
 *  written each second into that element, so the sentence around it -- which says linking
 *  cannot be undone -- stays the same DOM node while the clock runs. Replacing the sentence
 *  every second resets a screen reader's reading position and any text selection. */
function deadlineSentence(msg: Message, state: RevealState) {
  const clock = '<strong class="reveal-countdown"></strong>';
  if (state === 'pending') return msg('reveal-tl-deadline-opens', clock);
  if (state === 'open') return msg('reveal-tl-deadline-closes-permanent', clock);
  return null;
}

type Step = {when: string | null; what: string; done: boolean; now: boolean; upcoming: boolean};

/** The steps of each timeline kind. The old one has a waiting step after publication; the
 *  new one starts at the end of participation, and its last two dates are known only once
 *  the report is published. */
function timelineSteps(msg: Message, date: (value: string) => string, props: {
  kind: RevealKind; state: RevealState; closedAt: string | null; opensAt: string; closesAt: string | null;
  cooldownDays: number; windowDays: number;
}): Step[] {
  const {kind, state, closedAt, opensAt, closesAt, cooldownDays, windowDays} = props;
  const expired = state === 'expired';
  if (kind === 'fromParticipationEnd') {
    const published = closedAt !== null;
    const first = !published && (state === 'open' || state === 'revealed');
    const second = published && (state === 'open' || state === 'revealed');
    return [
      {when: date(opensAt), what: msg('reveal-tl-ended-what'), done: true, now: first, upcoming: false},
      {when: closedAt ? date(closedAt) : null, what: msg('reveal-tl-published-what', windowDays), done: published && !second, now: second, upcoming: !published},
      {when: closesAt ? date(closesAt) : null, what: msg('reveal-tl-closes-what'), done: false, now: expired, upcoming: !expired},
    ];
  }
  const firstNow = state === 'pending';
  const secondNow = state === 'open' || state === 'revealed';
  return [
    {when: closedAt ? date(closedAt) : null, what: msg('reveal-tl-closed-what', cooldownDays), done: true, now: firstNow, upcoming: false},
    {when: date(opensAt), what: msg('reveal-tl-opens-what', windowDays), done: expired, now: secondNow, upcoming: !secondNow && !expired},
    {when: closesAt ? date(closesAt) : null, what: msg('reveal-tl-closes-what'), done: false, now: expired, upcoming: !expired},
  ];
}

/** The identity-reveal timeline. Shared by the consultation workspace and the identity-reveal
 *  page, which receive the same dates under different field names.
 *
 *  The countdown runs only while there is a next boundary. When it reaches it the line is
 *  removed and `onBoundary` is called, so the page can fetch the state that follows instead
 *  of counting past it. */
export function RevealTimeline({kind = 'waitAfterPublication', state, closedAt, opensAt, closesAt, cooldownDays, windowDays, countdownTargetAt, onBoundary}: {
  kind?: RevealKind;
  state: RevealState;
  closedAt: string | null;
  opensAt: string;
  closesAt: string | null;
  cooldownDays: number;
  windowDays: number;
  countdownTargetAt: string | null;
  onBoundary?: () => void;
}) {
  const dates = useDateFormat();
  const msg = useMessage();
  const [passedTarget, setPassedTarget] = useState<string | null>(null);
  const deadline = useRef<HTMLParagraphElement>(null);
  const boundaryHandler = useRef(onBoundary);
  useEffect(() => {
    boundaryHandler.current = onBoundary;
  }, [onBoundary]);

  const target = countdownTargetAt !== passedTarget ? countdownTargetAt : null;
  const sentence = useMemo(() => {
    const text = target === null ? null : deadlineSentence(msg, state);
    return text === null ? null : richHtml(text);
  }, [msg, state, target]);

  useLayoutEffect(() => {
    const clock = deadline.current?.querySelector('.reveal-countdown');
    if (!sentence || !target || !clock) return undefined;
    let timer: ReturnType<typeof globalThis.setInterval> | undefined;
    const update = () => {
      const remaining = countdown(msg, target);
      if (remaining === null) {
        globalThis.clearInterval(timer);
        setPassedTarget(target);
        boundaryHandler.current?.();
        return false;
      }
      clock.textContent = remaining;
      return true;
    };
    if (update()) timer = globalThis.setInterval(update, 1000);
    return () => globalThis.clearInterval(timer);
  }, [msg, sentence, target]);

  const steps = timelineSteps(msg, dates.date, {kind, state, closedAt, opensAt, closesAt, cooldownDays, windowDays});
  return <div className="reveal-timeline">
    <ol className="reveal-track" aria-label={msg('reveal-tl-aria')}>
      {steps.map((step, index) => <li key={index} className={`reveal-node${step.done || (index === 0) ? ' reveal-node--done' : ''}${step.now ? ' reveal-node--now' : ''}`} {...(step.now ? {'aria-current': 'step' as const} : {})}>
        <span className="reveal-pip" aria-hidden="true" />
        {step.when !== null && <div className="reveal-when">{step.when}</div>}
        <div className="reveal-what">{step.what}{' '}<span className="sr-only">{stepStatus(msg, kind, index, step)}</span></div>
      </li>)}
    </ol>
    {sentence && <p ref={deadline} className="reveal-deadline" dangerouslySetInnerHTML={sentence} />}
  </div>;
}

/** The screen-reader status of a step, as before for the old timeline: its first step "in
 *  progress" while the wait runs, else "completed". */
function stepStatus(msg: Message, kind: RevealKind, index: number, step: Step) {
  if (index === 0 && kind === 'waitAfterPublication') return step.now ? msg('reveal-tl-step-inprogress') : msg('reveal-tl-step-completed');
  if (step.now) return msg('reveal-tl-step-current');
  if (step.done) return msg('reveal-tl-step-completed');
  return msg('reveal-tl-step-upcoming');
}
