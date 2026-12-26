import {useState} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {conversationLaneQuery, submitConsultationRequest} from '../../api/queries';
import {useMessage} from '../../i18n/messages';

type Lane = components['schemas']['ConversationLane'];
const messages = {
  pending: 'home-request-pending', approved: 'home-request-approved',
  declined: 'home-request-declined', blocked: 'home-request-blocked',
} as const;

export function ConsultationRequest({current, csrfToken}: {
  current: Lane['ownRequest']; csrfToken: string;
}) {
  const msg = useMessage();
  const client = useQueryClient();
  const [title, setTitle] = useState('');
  const [purpose, setPurpose] = useState('');
  const send = useMutation({
    mutationFn: () => submitConsultationRequest({title, purpose}, csrfToken),
    onSuccess: (ownRequest) => {
      client.setQueryData<Lane>(conversationLaneQuery('real').queryKey,
        (lane) => lane && {...lane, ownRequest});
      setTitle('');
      setPurpose('');
    },
  });
  const allowed = current?.status !== 'pending' && current?.status !== 'blocked';
  return <section className="home-section">
    {current && <div role="status">
      <p>{msg(messages[current.status], current.title)}</p>
      {current.reason && <p><bdi>{current.reason}</bdi></p>}
    </div>}
    {allowed && <details>
      <summary>{msg('home-request-heading')}</summary>
      <form className="consultation-request" onSubmit={(event) => {
        event.preventDefault();
        if (!send.isPending) send.mutate();
      }}>
        <p>{msg('home-request-about')}</p>
        <label>{msg('home-request-title')}
          <input required maxLength={255} value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label>{msg('home-request-purpose')}
          <textarea required maxLength={2000} rows={4} value={purpose} onChange={(event) => setPurpose(event.target.value)} />
        </label>
        <button type="submit" className="btn-primary" disabled={send.isPending || !title.trim() || !purpose.trim()}>
          {msg('home-request-send')}
        </button>
        {send.isError && <p role="alert">{msg('home-request-error')}</p>}
      </form>
    </details>}
  </section>;
}
