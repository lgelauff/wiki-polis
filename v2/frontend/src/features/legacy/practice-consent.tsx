import {useEffect, useRef} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {conversationWorkspaceQuery, postPracticeConsent} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {maintenanceCopy} from '../../maintenance';

type Prompt = components['schemas']['PracticeConsentPrompt'];

/** Whether a failed request is the server asking for the practice consent tick (#518). */
export function isConsentRequired(error: unknown): boolean {
  return error instanceof ApiContractError && error.code === 'consent_required';
}

/** The consent tick of a practice conversation (#518). Practice skips the join page, so the
 *  tick is asked here, once, before the first contribution: the visitor can look around, but
 *  every contribution is refused with `consent_required` until it is ticked. A refusal moves
 *  the focus to the tick. Ticking records it; the box then goes away with the refreshed
 *  workspace. */
export function PracticeConsent({slug, prompt, csrfToken}: {slug: string; prompt: Prompt; csrfToken: string}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const box = useRef<HTMLInputElement>(null);
  const record = useMutation({
    mutationFn: () => postPracticeConsent(slug, csrfToken),
    onSuccess: () => queryClient.invalidateQueries({queryKey: conversationWorkspaceQuery(slug).queryKey}),
  });
  useEffect(() => queryClient.getMutationCache().subscribe((event) => {
    if (event.type === 'updated' && isConsentRequired(event.mutation.state.error)) {
      box.current?.focus();
      box.current?.scrollIntoView?.({block: 'center'});
    }
  }), [queryClient]);
  // Two literal keys, so the message scanner sees both call sites.
  const label = prompt.messageKey === 'accept-consent-guest' ? msg('accept-consent-guest') : msg('accept-consent');
  return (
    <div className="landing-section" id="practice-consent" style={{marginBottom: '1rem'}}>
      <label className="consent-label" htmlFor="practice-consent-check">
        <input ref={box} type="checkbox" id="practice-consent-check" checked={record.isPending || record.isSuccess}
          disabled={record.isPending || record.isSuccess} aria-required="true"
          onChange={(event) => { if (event.target.checked) record.mutate(); }} />
        <span>{label}</span>
      </label>
      {record.error && <p className="error" role="alert">{maintenanceCopy(msg, record.error) ?? msg('conv-practice-consent-error')}</p>}
    </div>
  );
}
