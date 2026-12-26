import type {components} from '../../api/schema';
import type {Message} from '../../i18n/messages';

type Actor = Pick<components['schemas']['AdminAudit']['events'][number], 'actor' | 'actorKind'>;

export function actorLabel(msg: Message, event: Actor) {
  return event.actor ?? msg(event.actorKind === 'system' ? 'adminconv-activity-system'
    : event.actorKind === 'site_admin' ? 'adminconv-activity-admin' : 'adminconv-activity-unknown');
}
