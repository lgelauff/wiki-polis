import {useMutation, useQuery, useSuspenseQuery} from '@tanstack/react-query';
import {useState} from 'react';
import {useLocation} from 'react-router-dom';

import {changeRecognition, recognitionQuery, sessionQuery, sharedRecognitionQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {LegacyShell} from './legacy-shell';

function Credit({content}: {content: components['schemas']['RecognitionContent']}) {
  const msg = useMessage();
  return <figure>
    <figcaption>{msg('recognition-author', content.username, content.title)}</figcaption>
    <blockquote dir="auto">{content.statement}</blockquote>
  </figure>;
}

function Choices({slug}: {slug: string}) {
  const msg = useMessage();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const view = useQuery(recognitionQuery(slug));
  const save = useMutation({
    mutationFn: (body: components['schemas']['RecognitionChoice']) => changeRecognition(slug, session.csrfToken, body),
    onSettled: async () => { await view.refetch(); },
    retry: false,
  });
  // A refresh keeps what is on screen; only the first read, a retry and a choice replace it.
  if (view.isPending || !view.isFetchedAfterMount || (view.isError && view.isFetching) || save.isPending) return <p role="status">{msg('common-loading')}</p>;
  if (view.isError) return <p role="alert">{msg('recognition-error')} <button type="button"
    onClick={() => void view.refetch()}>{msg('conv-review-retry')}</button></p>;
  return <>
    {save.isError && <p role="alert">{msg('recognition-error')}</p>}
    {!view.data.length && <p role="status">{msg('recognition-unavailable')}</p>}
    {view.data.map(({selectionId, content, preview, shared, token}) =>
      // A changed preview starts over: the tick was for what was shown.
      <section key={`${selectionId}:${preview}`}>
        {(!shared || token) && content && <Credit content={content} />}
        {shared ? <>
          {token ? <label>{msg('recognition-copy')}
            <input type="text" readOnly value={window.location.origin + '/recognition#' + token}
              onFocus={(event) => event.target.select()} />
          </label> : <p>{msg('recognition-unavailable')}</p>}
          <button type="button" className="btn-small btn-muted"
            onClick={() => save.mutate({action: 'revoke', selectionId})}>{msg('recognition-revoke')}</button>
        </> : preview && content && <form onSubmit={(event) => {
          event.preventDefault();
          if (event.currentTarget.checkValidity()) {
            save.mutate({action: 'share', selectionId, preview, confirmDisclosure: true});
          }
        }}>
          <p>{msg('recognition-disclosure')}</p>
          <label><input type="checkbox" required /> {msg('recognition-confirm')}</label>{' '}
          <button type="submit" className="btn-small">{msg('recognition-create')}</button>
        </form>}
      </section>)}
  </>;
}

export function RecognitionControls({slug}: {slug: string}) {
  const msg = useMessage();
  const [open, setOpen] = useState(false);
  return <details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{msg('recognition-manage')}</summary>
    {open && <Choices slug={slug} />}
  </details>;
}

export function RecognitionPage() {
  const msg = useMessage();
  const {hash} = useLocation();
  const token = hash.slice(1);
  const valid = /^[0-9a-f]{48}$/.test(token);
  const view = useQuery({...sharedRecognitionQuery(token), enabled: valid});
  const title = msg('recognition-title');
  return <LegacyShell title={title}>
    <main className="container">
      <h1>{title}</h1>
      {valid && view.fetchStatus !== 'idle' ? <p role="status">{msg('common-loading')}</p>
        : valid && view.isSuccess ? <Credit content={view.data} /> : <p>{msg('recognition-unavailable')}</p>}
    </main>
  </LegacyShell>;
}
