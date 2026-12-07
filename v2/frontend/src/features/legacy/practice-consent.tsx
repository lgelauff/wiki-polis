import {useEffect, useRef} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {conversationWorkspaceQuery, postPracticeConsent} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {maintenanceCopy} from '../../maintenance';

type Prompt = components['schemas']['PracticeConsentPrompt'];

/** The label for each consent key the server can send. Exhaustive on purpose: a new key in
 *  the schema fails the typecheck here instead of silently showing another text than the one
 *  the server records. One literal key per entry, so the message scanner sees each call site. */
const CONSENT_LABELS = {
  'accept-consent': (msg) => msg('accept-consent'),
  'accept-consent-voucher': (msg) => msg('accept-consent-voucher'),
} satisfies Record<Prompt['messageKey'], (msg: Message) => string>;

/** Whether a failed request is the server asking for the practice consent tick (#518). */
export function isConsentRequired(error: unknown): boolean {
  return error instanceof ApiContractError && error.code === 'consent_required';
}

function focusedControl(box: HTMLElement | null): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body && active !== box ? active : null;
}

/** The consent tick of a practice conversation (#518). Practice skips the join page, so the
 *  tick is asked here, once, before the first contribution, with the same privacy heading
 *  and CC0 link as the join page: the visitor can look around, but every contribution is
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
  const record = useMutation({
    mutationFn: () => postPracticeConsent(slug, csrfToken),
    onSuccess: async () => {
      await queryClient.invalidateQueries({queryKey: conversationWorkspaceQuery(slug).queryKey});
      const target = refused.current;
      if (target?.isConnected) target.focus();
    },
  });
  useEffect(() => queryClient.getMutationCache().subscribe((event) => {
    // A write starts synchronously in its control's handler, so the control still has the
    // focus here; remember it in case the server refuses the write for the missing tick.
    if (event.type === 'added') lastActive.current = focusedControl(box.current);
    if (event.type === 'updated' && isConsentRequired(event.mutation.state.error)) {
      refused.current = lastActive.current;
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
      <label className="consent-label" htmlFor="practice-consent-check">
        <input ref={box} type="checkbox" id="practice-consent-check" checked={busy}
          aria-disabled={busy || undefined} aria-required="true"
          onChange={(event) => { if (event.target.checked && !busy) record.mutate(); }} />
        <span>{CONSENT_LABELS[prompt.messageKey](msg)}</span>
      </label>
      {record.error && <p className="error" role="alert">{maintenanceCopy(msg, record.error) ?? msg('conv-practice-consent-error')}</p>}
    </section>
  );
}
