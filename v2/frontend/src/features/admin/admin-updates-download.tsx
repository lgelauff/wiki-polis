import {useId, useState} from 'react';
import {useMutation, useQuery} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {postUpdatesDownload, updatesDownloadQuery} from '../../api/queries';
import {type Message, useMessage} from '../../i18n/messages';
import {useAnnounce} from './admin-announcer';

type FileKind = components['schemas']['UpdatesDownloadRequest']['file'];

/** Hand a file that was fetched with a POST to the browser's own download, under the
 *  server's name for it. The object URL is released a second later. */
function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  // Not at once: some browsers start the download only after this task ends.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** A refusal says who may download; any other failure is the generic one. */
function failure(msg: Message, error: unknown): string {
  const refused = error instanceof ApiContractError
    && (error.code === 'forbidden' || error.code === 'unauthorized');
  return msg(refused ? 'admin-updates-download-refused' : 'adminconv-command-failed');
}

/** Site admins only (#323): who agreed to updates for this one consultation, as two
 *  downloads: a CSV table with a column per channel, and a plain "User talk:Name" list of
 *  talk-page opt-ins. The screen shows what the files are for and the counts per channel,
 *  never a username. Folded; the counts are read only once it is opened. The page shows
 *  it to site admins only, and the server refuses everyone else and records each download. */
export function AdminUpdatesDownload({conversationId, csrfToken}: {conversationId: number; csrfToken: string}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const describedBy = useId();
  const [open, setOpen] = useState(false);
  const query = useQuery({...updatesDownloadQuery(conversationId), enabled: open});

  const download = useMutation({
    // Saved here and nothing returned: what a mutation returns stays in its state while
    // the section is on screen, and the file holds usernames.
    mutationFn: async (file: FileKind): Promise<void> => {
      const {blob, filename} = await postUpdatesDownload(conversationId, file, csrfToken);
      saveFile(blob, filename);
    },
    onError: (error) => {
      announce?.(failure(msg, error), 'assertive');
      // The counts may have changed since the section was opened.
      void query.refetch();
    },
  });

  const counts = query.data;

  function button(file: FileKind, label: string) {
    // aria-disabled, not disabled, so the button keeps focus while the file is made.
    return <button type="button" className="btn-small" data-file={file} aria-disabled={download.isPending}
      aria-describedby={describedBy} onClick={() => { if (!download.isPending) download.mutate(file); }}>{label}</button>;
  }

  return <div className="console-section">
    <div className="console-section-label">{msg('admin-updates-download-heading')}</div>
    <details className="phase-advanced" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{msg('admin-updates-download-summary')}</summary>
      {open && (query.isError ? <p className="admin-error">{failure(msg, query.error)}</p>
        : !counts ? <p className="muted">{msg('common-loading')}</p>
        : <div style={{marginTop: '.75rem'}}>
          <div id={describedBy}>
            <p style={{fontSize: 13, margin: '.5rem 0'}}>{msg('admin-updates-download-purpose')}</p>
            <p style={{fontSize: 13, margin: '.5rem 0'}}>{msg('admin-updates-download-counts', counts.email, counts.talk)}</p>
          </div>
          {/* A file with nobody in it is not offered: it would only add an audit row. */}
          {counts.email + counts.talk > 0 && <p style={{display: 'flex', gap: '.5rem', flexWrap: 'wrap', margin: '.5rem 0'}}>
            {button('csv', msg('admin-updates-download-btn-csv'))}
            {counts.talk > 0 && button('talk_list', msg('admin-updates-download-btn-talk'))}
          </p>}
          {download.isError && <p className="admin-error">{failure(msg, download.error)}</p>}
        </div>)}
    </details>
  </div>;
}
