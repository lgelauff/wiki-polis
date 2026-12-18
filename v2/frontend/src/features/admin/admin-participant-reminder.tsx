import {useId, useState, type FormEvent} from 'react';
import {useMutation, useQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {ApiContractError} from '../../api/client';
import {participantRemindersQuery, postParticipantReminder, postParticipantReminderRun} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {useAnnounce} from './admin-announcer';

type ReminderType = components['schemas']['ParticipantReminderType'];
type Queued = components['schemas']['ParticipantReminder'];
type Outcome = components['schemas']['ParticipantReminderOutcome'];

const TYPE_LABEL = {
  phase_opened: 'admin-staff-reminder-type-phase-opened',
  phase_closing: 'admin-staff-reminder-type-phase-closing',
  results: 'admin-staff-reminder-type-results',
  unanswered: 'admin-participant-reminder-type-unanswered',
} as const;

function statusLabel(msg: Message, status: Outcome['status']): string {
  switch (status) {
    case 'dry_run': return msg('admin-staff-reminder-outcome-dry-run');
    case 'combined': return msg('admin-staff-reminder-outcome-combined');
    case 'not_sent_limit': return msg('admin-staff-reminder-outcome-limit');
    case 'skipped_expired': return msg('admin-staff-reminder-outcome-expired');
    case 'skipped_optout': return msg('admin-staff-reminder-outcome-optout');
    case 'pending': return msg('admin-staff-reminder-outcome-pending');
    case 'failed': return msg('admin-participant-reminder-outcome-failed');
    // Not possible: participant reminders are a dry run.
    case 'sent': return status;
  }
}

/** One line per channel and outcome, as a count. Never a name. */
function outcomeText(msg: Message, outcome: Outcome): string {
  const channel = msg(outcome.channel === 'email' ? 'admin-reminder-test-channel-email' : 'admin-reminder-test-channel-talk');
  return msg('admin-participant-reminder-outcome', channel, statusLabel(msg, outcome.status), outcome.count);
}

function refusal(msg: Message, error: Error): string {
  const code = error instanceof ApiContractError ? error.code : null;
  switch (code) {
    case 'reminder_exists': return msg('admin-participant-reminder-exists');
    case 'day_not_allowed': return msg('admin-participant-reminder-day-not-allowed');
    case 'not_yet': return msg('admin-participant-reminder-not-yet');
    case 'reminders_paused': return msg('admin-staff-reminder-paused');
    case 'batch_busy': return msg('admin-staff-reminder-busy');
    case 'unknown_wiki': return msg('admin-staff-reminder-unknown-wiki');
    case 'not_due': return msg('admin-staff-reminder-not-due');
    default: return msg('adminconv-command-failed');
  }
}

/** A reminder can be run by hand from its day on, while a run still has something to do. */
function canRun(reminder: Queued, today: string): boolean {
  return reminder.sendDay <= today
    && (!reminder.handled || reminder.outcomes.some((outcome) => outcome.status === 'pending'));
}

/** Super admins only (#576 part c): queue one reminder to this consultation's participants
 *  (a message type and a day), and run a queued one by hand. Everything shown is a count;
 *  no participant is named. Participant reminders are a dry run: nothing is sent. Folded;
 *  the state is read only once it is opened. The page shows it to site admins only, and the
 *  server refuses everyone else. */
export function AdminParticipantReminder({conversationId, csrfToken}: {conversationId: number; csrfToken: string}) {
  const msg = useMessage();
  const announce = useAnnounce();
  const describedBy = useId();
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<ReminderType | null>(null);
  const [chosenDay, setChosenDay] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const query = useQuery({...participantRemindersQuery(conversationId), enabled: open});

  function failed(failure: Error) {
    const text = refusal(msg, failure);
    setError(text);
    announce?.(text, 'assertive');
    void query.refetch();
  }

  const queue = useMutation({
    mutationFn: (body: {reminderType: ReminderType; sendDay: string}) =>
      postParticipantReminder(conversationId, body, csrfToken),
    onMutate: () => setError(null),
    onSuccess: () => { announce?.(msg('admin-participant-reminder-queued')); void query.refetch(); },
    onError: failed,
  });
  const run = useMutation({
    mutationFn: (reminderId: number) => postParticipantReminderRun(conversationId, reminderId, csrfToken),
    onMutate: () => { setError(null); announce?.(msg('admin-staff-reminder-running')); },
    onSuccess: () => { announce?.(msg('admin-participant-reminder-run-done')); void query.refetch(); },
    onError: failed,
  });

  const state = query.data;
  const type = state && chosen && state.reminderTypes.includes(chosen) ? chosen : state?.reminderTypes[0];
  const day = state ? chosenDay ?? state.today : '';
  // People choose their reminders per message type (#576 part b), so the counts follow the type.
  const counts = state && type ? state.counts[type] : undefined;
  const email = counts?.email ?? 0;
  const talk = counts?.talk ?? 0;
  // The cap is per day and shared by all consultations: for today what is left of it, for a later day the cap.
  const overCap = state ? Math.max(email - (day === state.today ? state.emailRoomToday : state.emailCap), 0) : 0;
  const busy = queue.isPending || run.isPending;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!type || !day || busy) return;
    if (globalThis.confirm(msg('admin-participant-reminder-confirm', day, email, talk))) {
      queue.mutate({reminderType: type, sendDay: day});
    }
  }

  return <div className="console-section">
    <div className="console-section-label">{msg('admin-participant-reminder-heading')}</div>
    <details className="phase-advanced" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{msg('admin-participant-reminder-summary')}</summary>
      {open && (query.isError ? <p className="admin-error">{msg('adminconv-command-failed')}</p>
        : !state ? <p className="muted">{msg('common-loading')}</p>
        : <>
          <p className="muted" style={{fontSize: 13, margin: '.5rem 0'}}>{msg('admin-participant-reminder-dry-run')}</p>
          {!type ? <p className="muted" style={{fontSize: 13}}>{msg('admin-staff-reminder-not-due')}</p>
            : <form style={{marginTop: '.75rem'}} onSubmit={submit}>
              <div className="edit-row-fields">
                <label>{msg('admin-staff-reminder-label-type')}<select value={type} onChange={(event) => setChosen(event.target.value as ReminderType)}>
                  {state.reminderTypes.map((key) => <option key={key} value={key}>{msg(TYPE_LABEL[key])}</option>)}
                </select></label>
                <label>{msg('admin-participant-reminder-label-day')}<input type="date" required min={state.today} max={state.lastDay} value={day} onChange={(event) => setChosenDay(event.target.value)} /></label>
              </div>
              <div id={describedBy}>
                <p data-warning="counts" style={{fontSize: 13, margin: '.5rem 0'}}>{msg('admin-participant-reminder-counts', email, talk)}</p>
                {overCap > 0 && <p data-warning="over-cap" style={{fontSize: 13, margin: '.5rem 0'}}>{msg('admin-participant-reminder-over-cap', overCap)}</p>}
                <p data-warning="wiki" style={{fontSize: 13, margin: '.5rem 0'}}>{msg(state.automatedSendApproved ? 'admin-staff-reminder-approved' : 'admin-participant-reminder-not-approved', state.wikiHost ?? state.wiki)}</p>
              </div>
              {/* aria-disabled, not disabled, so the button keeps focus while the request runs. */}
              <button type="submit" aria-disabled={busy} aria-describedby={describedBy}>{msg('admin-participant-reminder-queue-btn')}</button>
            </form>}
          {error && <p className="admin-error">{error}</p>}
          {state.reminders.length > 0 && <table className="admin-table" style={{marginTop: '.75rem'}} aria-label={msg('admin-participant-reminder-heading')}>
            <thead><tr>
              <th scope="col">{msg('admin-staff-reminder-label-type')}</th>
              <th scope="col">{msg('admin-participant-reminder-th-day')}</th>
              <th scope="col">{msg('admin-th-status')}</th>
              <th scope="col">{msg('admin-th-actions')}</th>
            </tr></thead>
            <tbody>{state.reminders.map((reminder) => <tr key={reminder.reminderId}>
              <td>{msg(TYPE_LABEL[reminder.reminderType])}</td>
              <td>{reminder.sendDay}</td>
              <td>{!reminder.handled ? msg('admin-participant-reminder-waiting')
                : reminder.outcomes.length === 0 ? msg('admin-participant-reminder-nobody')
                : <ul style={{margin: 0, paddingInlineStart: '1.1em'}}>{reminder.outcomes.map((outcome) =>
                  <li key={`${outcome.channel}-${outcome.status}`}>{outcomeText(msg, outcome)}</li>)}</ul>}</td>
              <td>{canRun(reminder, state.today) && <button type="button" className="btn-small" aria-disabled={busy} onClick={() => { if (!busy) run.mutate(reminder.reminderId); }}>{msg('admin-participant-reminder-run-btn')}</button>}</td>
            </tr>)}</tbody>
          </table>}
        </>)}
    </details>
  </div>;
}
