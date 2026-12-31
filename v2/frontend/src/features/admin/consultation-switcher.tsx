import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';

import {adminCatalogQuery, adminHomeQuery} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';

/** Only ask for a list when the operator opens it. Site admins may work outside
 *  their assigned consultations. The role list is sufficient for everyone else. */
export function ConsultationSwitcher({current, siteAdmin}: {current: number; siteAdmin: boolean}) {
  const msg = useMessage();
  const [open, setOpen] = useState(false);
  const catalog = useQuery({...adminCatalogQuery(), enabled: open && siteAdmin});
  const home = useQuery({...adminHomeQuery(), enabled: open && !siteAdmin});
  const query = siteAdmin ? catalog : home;
  const rows = query.data?.conversations.filter(({id}) => id !== current) ?? [];

  return <details className="admin-shell__consultations" open={open}
    onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{msg('admin-switch-consultation')}</summary>
    {open && (query.isError ? <p role="alert">{msg('adminconv-command-failed')}</p>
      : query.isPending ? <p role="status">{msg('common-loading')}</p>
      : !rows.length ? <p>{msg('admin-switch-empty')}</p>
      : <ul>{rows.map(({id, title, links}) => (
        <li key={id}><InternalLink href={'overview' in links ? links.overview : links.manage}>
          {title}
        </InternalLink></li>
      ))}</ul>)}
  </details>;
}
