import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';

type AccessLost = components['schemas']['ConversationWorkspaceAccessLost'];

/** "Joined, access lost" (#405 part c): the notice at the top of a process the person
 *  still reads, but can no longer add to. The reason is one whole message per gating
 *  type; the organizer's "How to ask for access" text follows as they wrote it. */
export function AccessLostNotice({accessLost, title}: {accessLost: AccessLost; title: string}) {
  const msg = useMessage();
  const invite = accessLost.gatingType === 'invite_only';
  const heading = invite ? msg('forbidden-lost-invite-heading') : msg('forbidden-lost-heading');
  const body = invite
    ? msg('forbidden-lost-invite-body', escapeHtml(title))
    : msg('forbidden-lost-body', escapeHtml(title));
  return (
    <section className="landing-section access-lost-notice" id="access-lost-notice" aria-labelledby="access-lost-heading">
      <h2 id="access-lost-heading" style={{fontSize: 18, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .5rem'}}>{heading}</h2>
      <p style={{margin: '0 0 .5rem'}} dangerouslySetInnerHTML={richHtml(body)} />
      <p style={{margin: 0}}>{msg('conv-access-lost-kept')}</p>
      {accessLost.requestText && (
        <>
          <h3 style={{fontSize: 15, fontWeight: 600, color: 'var(--ink)', margin: '1rem 0 .25rem'}}>{msg('conv-access-lost-ask-heading')}</h3>
          {/* Organizer-written text: shown as typed, never through the catalogue. */}
          <p style={{margin: 0, whiteSpace: 'pre-line'}}>{accessLost.requestText}</p>
        </>
      )}
    </section>
  );
}

/** Whether a failed request is the shared refusal for someone who joined and lost access. */
function accessLostRefusal(error: unknown): {reason?: unknown; gatingType?: unknown} | null {
  if (!(error instanceof ApiContractError) || error.code !== 'access_required') return null;
  const details = error.details as {viewer?: unknown; reason?: unknown; gatingType?: unknown} | undefined;
  return details?.viewer === 'access_lost' ? details : null;
}

/** What an action refused for lost access says inline, in place of the generic error: the
 *  gating type's reason, and that nothing was saved. The typed text stays where it was.
 *  Null for any other error. */
export function accessLostRefusalCopy(msg: Message, error: unknown): string | null {
  const details = accessLostRefusal(error);
  if (!details) return null;
  return details.reason === 'access-invite-required'
    ? msg('conv-access-lost-refused-invite')
    : msg('conv-access-lost-refused');
}
