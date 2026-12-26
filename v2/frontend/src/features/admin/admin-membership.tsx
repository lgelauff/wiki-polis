import type {components} from '../../api/schema';
import {useDateFormat} from '../../i18n/dates';
import {useMessage} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {roleLabel} from '../../i18n/server-labels';

/** The roster omits roles when the viewer may see only pseudonyms. */
export function Membership({participant}: {participant: components['schemas']['AdminParticipant']}) {
  const msg = useMessage();
  const {date} = useDateFormat();
  if (!participant.joinedOn && !participant.roles?.length) return null;
  return <span className="admin-row__suffix">
    {participant.roles?.map((role) => <span key={role}>{' · '}{roleLabel(msg, role)}</span>)}
    {participant.joinedOn && <>{' · '}{msg('admin-participants-joined', date(participant.joinedOn))}</>}
  </span>;
}


/** Link to the consultation-level totals. Never pass a participant or batch id. */
export function CodeMembershipNotice({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  return <p className="admin-note">
    {msg('admin-participants-codes-private')}{' '}
    <InternalLink href={`/admin/conversations/${conversationId}/settings/vouchers`}>
      {msg('admin-participants-batch-totals')}
    </InternalLink>
  </p>;
}
