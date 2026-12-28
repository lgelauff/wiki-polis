import {useState, type FormEvent} from 'react';
import {useMutation, useSuspenseQuery} from '@tanstack/react-query';
import {Link} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import {
  adminTerminationQuery,
  deleteAdminConversation,
} from '../../api/queries';
import {InternalLink} from '../../internal-link';
import {useMessage} from '../../i18n/messages';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';

export function AdminTerminationPage({conversationId, csrfToken}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(adminTerminationQuery(conversationId));
  const [confirmation, setConfirmation] = useState('');
  const mutation = useMutation({
    mutationFn: () => deleteAdminConversation(conversationId, csrfToken),
  });
  const eligible = data.deletion.state === 'eligible';
  const confirmed = confirmation === data.conversation.title;
  const code = mutation.error instanceof ApiContractError ? mutation.error.code : null;
  const error = code === 'deletion_verification_unavailable' ? msg('adminconv-delete-unverified')
    : code === 'deletion_blocked_by_votes' ? msg('admin-termination-has-votes')
    : code === 'upstream_unavailable' ? msg('admin-termination-hide-failed')
    : code === 'command_outcome_unknown' ? msg('admin-termination-unknown')
    : mutation.error ? msg('admin-termination-failure') : null;
  const blocked = data.deletion.state === 'blocked_by_votes';
  const state = eligible ? msg('admin-termination-eligible')
    : blocked ? msg('admin-termination-blocked') : msg('admin-termination-unavailable');
  const reason = eligible ? msg('adminconv-delete-available')
    : blocked ? msg('admin-termination-has-votes') : msg('adminconv-delete-unverified');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!eligible || !confirmed) return;
    if (globalThis.confirm(
      msg('admin-termination-confirm', data.conversation.title),
    )) mutation.mutate();
  }

  if (mutation.data) {
    return (
      <main className="termination-shell" id="main">
        <section className="termination-receipt" role="status">
          <p className="eyebrow">{msg('admin-termination-complete')}</p>
          <h1>{msg('admin-termination-deleted')}</h1>
          <p>{msg('admin-termination-receipt')}</p>
          <InternalLink href={mutation.data.links.admin}>{msg('admin-termination-return')}</InternalLink>
        </section>
      </main>
    );
  }

  return (
    <main className="termination-shell" id="main">
      <nav className="record-breadcrumb" aria-label={msg('admin-termination-breadcrumb')}>
        {/* Deleting is for site admins, so the way back is their dashboard, where the receipt's
            link goes too (#538); /admin is Admin home now. */}
        <Link to="/site-admin">{msg('admin-site-dashboard')}</Link><span aria-hidden="true">/</span>
        <Link to={data.links.lifecycle}>{data.conversation.title}</Link><span aria-hidden="true">/</span>
        <span>{msg('admin-termination-delete')}</span>
      </nav>
      <header className="termination-heading">
        <p className="eyebrow">{msg('admin-termination-only')}</p>
        <h1>{msg('admin-termination-title')}</h1>
        <p>{msg('admin-termination-help')}</p>
      </header>

      <section className="termination-record" data-state={data.deletion.state}>
        <div>
          <span>{msg('admin-termination-record')}</span>
          <h2>{data.conversation.title}</h2>
          <code>{data.conversation.slug}</code>
        </div>
        <dl>
          <div><dt>{msg('admin-termination-eligibility')}</dt><dd>{state}</dd></div>
          <div><dt>{msg('admin-termination-votes')}</dt><dd>{data.deletion.validVoteCount ?? msg('admin-termination-unavailable')}</dd></div>
        </dl>
      </section>

      <section className="termination-decision" aria-labelledby="termination-decision-heading">
        <div>
          <p className="eyebrow">{msg('admin-termination-check')}</p>
          <h2 id="termination-decision-heading">{eligible ? msg('admin-termination-empty') : msg('admin-termination-cannot')}</h2>
          <p>{reason}</p>
          {!eligible && <Link to={data.links.lifecycle}>{msg('admin-termination-back')}</Link>}
        </div>
        {eligible && (
          <form onSubmit={submit}>
            <label htmlFor="termination-confirmation">
              {withNodes(msg('admin-termination-type', nodeSlot(0)), <strong>{data.conversation.title}</strong>)}
            </label>
            <input
              id="termination-confirmation"
              value={confirmation}
              autoComplete="off"
              onChange={(event) => setConfirmation(event.target.value)}
            />
            <button type="submit" disabled={!confirmed || mutation.isPending}>
              {mutation.isPending ? msg('admin-termination-deleting') : msg('admin-termination-submit')}
            </button>
            <p>{msg('admin-termination-verify')}</p>
            {error && <p className="termination-error" role="alert">{error}</p>}
          </form>
        )}
      </section>
    </main>
  );
}
