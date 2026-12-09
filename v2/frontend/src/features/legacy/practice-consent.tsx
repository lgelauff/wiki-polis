import {useEffect, useRef, useState} from 'react';
import {flushSync} from 'react-dom';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {conversationWorkspaceQuery, postPracticeConsent} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {InternalLink} from '../../internal-link';
import {maintenanceCopy} from '../../maintenance';

type Prompt = components['schemas']['PracticeConsentPrompt'];

/** The label for each consent key the server can send. Exhaustive on purpose: a new key in
 *  the schema fails the typecheck here instead of silently showing another text than the one
 *  the server records. One literal key per entry, so the message scanner sees each call site. */
const CONSENT_LABELS = {
  'accept-consent': (msg) => msg('accept-consent'),
  'accept-consent-voucher': (msg) => msg('accept-consent-voucher'),
} satisfies Record<Prompt['messageKey'], (msg: Message) => string>;

const PRACTICE_CONSENT_MUTATION_KEY = ['practice-consent'] as const;

/** Whether a failed request is the server asking for the consent tick (#518). */
export function isConsentRequired(error: unknown): boolean {
  return error instanceof ApiContractError && error.code === 'consent_required';
}

/** What a contribution refused for the missing tick says, in place of the generic error:
 *  that nothing was saved, and what to do. Null for any other error. */
export function consentRefusalCopy(msg: Message, error: unknown): string | null {
  return isConsentRequired(error) ? msg('conv-consent-needed') : null;
}

/** Clears a contribution's `consent_required` error once the tick is saved, so the refusal
 *  does not stay on screen after the participant did what it asked. */
export function useClearedByConsent(error: unknown, reset: () => void) {
  const queryClient = useQueryClient();
  const refused = isConsentRequired(error);
  const clear = useRef(reset);
  clear.current = reset;
  useEffect(() => {
    if (!refused) return undefined;
    return queryClient.getMutationCache().subscribe((event) => {
      if (event.type === 'updated' && event.action.type === 'success'
          && event.mutation.options.mutationKey?.[0] === PRACTICE_CONSENT_MUTATION_KEY[0]) clear.current();
    });
  }, [queryClient, refused]);
}

function focusedControl(box: HTMLElement | null): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body && active !== box ? active : null;
}

/** The consent tick asked in the conversation (#518). Practice skips the join page, and a
 *  participation from before #517 joined without the tick (Q73), so the tick is asked here,
 *  once, before the next contribution, with the same privacy heading, CC0
 *  link and privacy-policy link as the join page: the visitor can look around, but every contribution is
 *  refused with `consent_required` until it is ticked. A refusal moves the focus to the
 *  tick; once the tick is saved, the focus goes back to the control that was refused. The
 *  box stays focusable while saving (aria-disabled, not disabled), so the focus is never
 *  dropped to the page. The section goes away with the refreshed workspace. */
export function PracticeConsent({slug, prompt, csrfToken}: {slug: string; prompt: Prompt; csrfToken: string}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const box = useRef<HTMLInputElement>(null);
  const lastActive = useRef<HTMLElement | null>(null);
  const refused = useRef<HTMLElement | null>(null);
  // Whether a contribution was refused for the missing tick. The refusal itself renders
  // next to the refused control (role="alert"), but the focus lands on the tick first, so
  // the tick also carries the reason (#659).
  const [refusal, setRefusal] = useState(false);
  const record = useMutation({
    mutationKey: PRACTICE_CONSENT_MUTATION_KEY,
    mutationFn: () => postPracticeConsent(slug, csrfToken),
    onSuccess: async () => {
      await queryClient.invalidateQueries({queryKey: conversationWorkspaceQuery(slug).queryKey});
      // Back to the refused control; after a tick given first, this section is gone, so
      // the focus goes to the active tab, else the page's main region, never to <body>.
      const target = [refused.current, document.querySelector<HTMLElement>('.tab-btn--active'),
        document.getElementById('main')].find((element) => element?.isConnected);
      target?.focus();
    },
  });
  useEffect(() => queryClient.getMutationCache().subscribe((event) => {
    // A write starts synchronously in its control's handler, so the control still has the
    // focus here; remember it in case the server refuses the write for the missing tick.
    if (event.type === 'added') lastActive.current = focusedControl(box.current);
    if (event.type === 'updated' && isConsentRequired(event.mutation.state.error)) {
      refused.current = lastActive.current;
      // Rendered before the focus moves, so the tick is announced with its description.
      flushSync(() => setRefusal(true));
      box.current?.focus();
      box.current?.scrollIntoView?.({block: 'center'});
    }
  }), [queryClient]);
  const busy = record.isPending || record.isSuccess;
  return (
    <section className="landing-section" id="practice-consent" aria-labelledby="practice-consent-heading" style={{marginBottom: '1rem'}}>
      <h2 id="practice-consent-heading">{msg('accept-privacy-heading')}</h2>
      <p dangerouslySetInnerHTML={richHtml(msg('accept-licence-intro',
        `<a href="https://creativecommons.org/publicdomain/zero/1.0/" target="_blank" rel="noopener">`
        + `${escapeHtml(msg('accept-licence-link'))}<span class="sr-only"> ${escapeHtml(msg('common-opens-in-new-tab'))}</span></a>`))} />
      {/* A new tab, so the conversation the visitor is in is not lost (as on the join page). */}
      <p><InternalLink href="/privacy" target="_blank" rel="noopener">{msg('base-privacy-link')}<span className="sr-only"> {msg('common-opens-in-new-tab')}</span></InternalLink></p>
      <label className="consent-label" htmlFor="practice-consent-check">
        <input ref={box} type="checkbox" id="practice-consent-check" checked={busy}
          aria-disabled={busy || undefined} aria-required="true"
          aria-describedby={refusal ? 'practice-consent-needed' : undefined}
          onChange={(event) => { if (event.target.checked && !busy) record.mutate(); }} />
        <span>{CONSENT_LABELS[prompt.messageKey](msg)}</span>
      </label>
      {refusal && <p className="error" id="practice-consent-needed">{msg('conv-consent-needed')}</p>}
      {record.error && <p className="error" role="alert">{maintenanceCopy(msg, record.error) ?? msg('conv-practice-consent-error')}</p>}
    </section>
  );
}
