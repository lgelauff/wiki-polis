import type {components} from '../../api/schema';
import type {Message} from '../../i18n/messages';

type Row = components['schemas']['StaffReminderDryRunResponse']['data']['rows'][number];

export const TYPE_LABEL = {
  phase_opened: 'admin-staff-reminder-type-phase-opened',
  phase_closing: 'admin-staff-reminder-type-phase-closing',
  results: 'admin-staff-reminder-type-results',
  unanswered: 'admin-participant-reminder-type-unanswered',
} as const;

export function channelLabel(msg: Message, channel: Row['channel']): string {
  return msg(channel === 'email' ? 'admin-reminder-test-channel-email' : 'admin-reminder-test-channel-talk');
}

export function statusLabel(msg: Message, status: Row['status']): string {
  switch (status) {
    case 'dry_run': return msg('admin-staff-reminder-outcome-dry-run');
    case 'sent': return msg('admin-staff-reminder-outcome-sent');
    case 'combined': return msg('admin-staff-reminder-outcome-combined');
    case 'not_sent_limit': return msg('admin-staff-reminder-outcome-limit');
    case 'skipped_expired': return msg('admin-staff-reminder-outcome-expired');
    case 'skipped_optout': return msg('admin-staff-reminder-outcome-optout');
    case 'pending': return msg('admin-staff-reminder-outcome-pending');
    case 'delayed_not_emailable': return msg('admin-staff-reminder-outcome-delayed');
    case 'failed': return msg('admin-participant-reminder-outcome-failed');
  }
}
