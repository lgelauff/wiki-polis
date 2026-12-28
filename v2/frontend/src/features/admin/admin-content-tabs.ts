import type {Message} from '../../i18n/messages';
import type {SectionTab} from './admin-tab-strip';

export function contentTabs(conversationId: number, msg: Message): SectionTab[] {
  const base = `/admin/conversations/${conversationId}/content`;
  return [
    {id: 'statements', label: msg('adminconv-card-statements'), href: `${base}/statements`},
    {id: 'arguments', label: msg('featured-arguments-label'), href: `${base}/arguments`},
    {id: 'participants', label: msg('adminconv-card-participants'), href: `${base}/participants`},
  ];
}