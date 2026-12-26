import {createContext, useContext, type ReactNode} from 'react';

import {useMessage, type Message} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {FeatureToggle, useFeaturePreference} from './feature-toggle';

/** Optional help belongs to a participating account, after consent and while it has access. */
export const HelpAvailable = createContext(false);

export function useHelpPreference(feature: keyof typeof cards | 'writingTips' | undefined, csrfToken: string) {
  return useFeaturePreference(useContext(HelpAvailable) ? feature : undefined, csrfToken);
}

type Topic = 'participation' | 'statements' | 'arguments' | 'reports';

export function HelpLink({topic}: {topic: Topic}) {
  const msg = useMessage();
  return <InternalLink href={`/help/${topic}`} target="_blank" rel="noopener">
    {msg('conv-tip-guide')}<span className="sr-only"> {msg('common-opens-in-new-tab')}</span>
  </InternalLink>;
}

type Card = {name: string; text: string; topic: Topic};
const cards = {
  nextStatementTip: (msg) => ({
    name: msg('conv-triad-next-title'), text: msg('conv-triad-next-sub'), topic: 'participation',
  }),
  rewordTip: (msg) => ({
    name: msg('conv-triad-suggest-title'), text: msg('conv-triad-suggest-sub'), topic: 'statements',
  }),
  proposeTip: (msg) => ({
    name: msg('conv-triad-newstmt-title'), text: msg('conv-tip-propose'), topic: 'statements',
  }),
  argumentsTip: (msg) => ({
    name: msg('conv-tab-arguments'), text: msg('conv-tip-arguments'), topic: 'arguments',
  }),
  reportTip: (msg) => ({
    name: msg('conv-read-report'), text: msg('conv-tip-report'), topic: 'reports',
  }),
} satisfies Record<string, (msg: Message) => Card>;

export type ExploreTip = 'nextStatementTip' | 'rewordTip' | 'proposeTip';

/** One slot per response. A meta statement may defer Reword, and the vote that unlocks
 *  Propose can be the last one. Only the current Explore panel remembers the sequence.
 *  Merely reading a card never creates an account preference. */
export function nextExploreTip(offered: ExploreTip[], options: {
  next: boolean; reword: boolean; propose: boolean; justUnlocked: boolean;
}): ExploreTip | undefined {
  if (options.next && !offered.includes('nextStatementTip')) return 'nextStatementTip';
  const propose = options.propose && !offered.includes('proposeTip');
  if (propose && options.justUnlocked) return 'proposeTip';
  if (options.reword && !offered.includes('rewordTip')) return 'rewordTip';
  if (propose) return 'proposeTip';
  return undefined;
}

/** Keep the action itself outside of the switchable content. Neither a disabled tip nor
 *  a failed preferences request can hide a button, change its label or take its focus. */
export function HelpCard({feature, csrfToken, children, pointer}: {
  feature: keyof typeof cards | undefined;
  csrfToken: string;
  children?: ReactNode;
  pointer?: 'start' | 'middle' | 'end';
}) {
  const msg = useMessage();
  const preference = useHelpPreference(feature, csrfToken);
  const card = feature && cards[feature](msg);
  const name = card && msg('conv-tip-name', card.name);
  return <div className="help-frame" onKeyDown={(event) => {
    if (event.key === 'Escape' && preference.enabled && !event.repeat) {
      event.stopPropagation();
      if (event.target instanceof HTMLAnchorElement) {
        event.currentTarget.querySelector<HTMLButtonElement>('[role="switch"]')?.focus();
      }
      preference.toggle();
    }
  }}>
    {children}
    {card && name && (preference.enabled !== undefined || preference.readFailed) && <div
      className={`help-card${preference.enabled ? ' at-orient' : ''}`} data-pointer={pointer}>
      {preference.enabled && !pointer && <span className="at-orient-icon" aria-hidden="true">?</span>}
      <div className="at-orient-body" aria-live="polite">
        {preference.enabled && <p>{card.text} <HelpLink topic={card.topic} /></p>}
        {preference.saveFailed && <p className="error" role="alert">{msg('conv-feature-save-failed')}</p>}
      </div>
      <FeatureToggle name={name} preference={preference} />
    </div>}
  </div>;
}
