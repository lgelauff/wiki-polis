import {useState, type ReactNode} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {checkReminderMail, putReminderSettings, reminderSettingsQuery, sessionQuery} from '../../api/queries';
import {InternalLink} from '../../internal-link';
import {useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {maintenanceCopy} from '../../maintenance';
import {LegacyShell} from './legacy-shell';
import {LoginPrompt, useFocusOnArrival} from './login-prompt';

type Consultation = components['schemas']['ReminderSettingsConsultation'];
type Settings = components['schemas']['ReminderSettings'];
type Channel = keyof Settings;
type ReminderType = keyof components['schemas']['ReminderTypeSettings'];
type CheckOutcome = components['schemas']['ReminderMailCheckResponse']['data']['outcome'];

const CHANNELS: readonly Channel[] = ['email', 'talk'];
const TYPES: readonly ReminderType[] = ['phase_opened', 'phase_closing', 'results', 'unanswered'];

function channelLabels(msg: Message, mailPaused: boolean): Record<Channel, string> {
  return {
    // The header is part of every wiki-mail box's name, so a paused box is announced as paused.
    email: msg(mailPaused ? 'reminder-settings-col-email-paused' : 'reminder-settings-col-email'),
    talk: msg('reminder-settings-col-talk'),
  };
}

/** The link to the account preferences on Meta-Wiki, where wiki-mail is switched on. */
function emailSettingsLink(msg: Message): string {
  return `<a href="https://meta.wikimedia.org/wiki/Special:Preferences#mw-prefsection-personal" target="_blank" rel="noopener">`
    + `${escapeHtml(msg('accept-notify-add-email'))}<span class="sr-only"> ${escapeHtml(msg('common-opens-in-new-tab'))}</span></a>`;
}

function typeLabels(msg: Message): Record<ReminderType, string> {
  return {
    phase_opened: msg('reminder-settings-type-phase-opened'),
    phase_closing: msg('reminder-settings-type-phase-closing'),
    results: msg('reminder-settings-type-results'),
    unanswered: msg('reminder-settings-type-unanswered'),
  };
}

/** The signed-in page where a person changes or stops their reminders (#576 part b). The stop
 *  link in every reminder points here; it carries no token, so a visitor who is not logged in
 *  gets the login prompt and comes back. An access-code account gets no reminders, so it is
 *  told so and never asked for its settings. */
export function ReminderSettingsPage() {
  const {data: session} = useSuspenseQuery(sessionQuery());
  if (session.state === 'voucher') return <NoReminders />;
  if (session.state !== 'authenticated') return <LoginPrompt />;
  return <OwnReminderSettings csrfToken={session.csrfToken} emailable={Boolean(session.user?.emailable)} />;
}

function Page({children}: {children: ReactNode}) {
  const msg = useMessage();
  const heading = useFocusOnArrival<HTMLHeadingElement>();
  return (
    <LegacyShell title={msg('reminder-settings-doc-title')}>
      <div className="container" style={{maxWidth: 700, paddingTop: '2rem'}}>
        <h1 ref={heading} tabIndex={-1} style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{msg('reminder-settings-heading')}</h1>
        {children}
        <p style={{marginTop: '1.5rem'}}>
          <InternalLink href="/consultations" style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>{msg('login-prompt-back')}</InternalLink>
        </p>
      </div>
    </LegacyShell>
  );
}

function NoReminders() {
  const msg = useMessage();
  return <Page><p style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, maxWidth: 520}}>{msg('reminder-settings-voucher')}</p></Page>;
}

function OwnReminderSettings({csrfToken, emailable}: {csrfToken: string; emailable: boolean}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(reminderSettingsQuery());
  const mailOn = data.consultations.some((item) => TYPES.some((type) => item.settings.email[type]));
  return (
    <Page>
      <p style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 .5rem', maxWidth: 560}}>{msg('reminder-settings-intro')}</p>
      <p className="muted" style={{fontSize: 13, lineHeight: 1.6, margin: '0 0 .5rem', maxWidth: 560}}>{msg('reminder-settings-talk-public')}</p>
      {/* What the unanswered-items reminder tells, before anyone ticks it: it is off until they do,
          on both channels (#602). The number is the site-wide one, the same for everyone. */}
      <p className="muted" data-unanswered-help style={{fontSize: 13, lineHeight: 1.6, margin: '0 0 1rem', maxWidth: 560}}>{msg('reminder-settings-unanswered-help', data.unansweredThreshold)}</p>
      <MailPause paused={data.mailPaused} csrfToken={csrfToken} />
      {/* A warning, not a lock: the ticks stay usable, since the account may be able to
          receive wiki-mail again by the time a reminder goes out. While wiki-mail is paused
          the pause says it, so this one stays away. */}
      {mailOn && !emailable && !data.mailPaused && (
        <p className="close-warning" role="status" style={{fontSize: 13, margin: '0 0 1rem'}} dangerouslySetInnerHTML={richHtml(
          msg('reminder-settings-not-emailable', emailSettingsLink(msg)))} />
      )}
      {data.consultations.length === 0
        ? <p className="muted">{msg('reminder-settings-empty')}</p>
        : data.consultations.map((item) => <ConsultationSettings key={item.slug} item={item} csrfToken={csrfToken} mailPaused={data.mailPaused} />)}
    </Page>
  );
}

/** Wiki-mail paused for this person (#580): the account could not receive it twice, so Proto
 *  stopped trying. "Check again" asks the wiki now; the server ends the pause only when the
 *  account can receive wiki-mail, and the page shows what it answered. The ticks are not
 *  locked: the person's choices stay as they are and can still be changed or switched off. */
function MailPause({paused, csrfToken}: {paused: boolean; csrfToken: string}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const [outcome, setOutcome] = useState<CheckOutcome | null>(null);
  const queryKey = reminderSettingsQuery().queryKey;
  const check = useMutation({
    mutationFn: () => checkReminderMail(csrfToken),
    onMutate: () => setOutcome(null),
    onSuccess: (answer) => {
      setOutcome(answer.outcome);
      if (answer.outcome === 'resumed' || answer.outcome === 'not_paused') {
        queryClient.setQueryData(queryKey, (current) => current && {...current, mailPaused: false});
        // The session says whether the account can receive wiki-mail; it has just changed.
        void queryClient.invalidateQueries({queryKey: sessionQuery().queryKey});
      }
    },
    // A failed request may still have ended the pause: ask again, so the page shows what is true.
    onError: () => void queryClient.invalidateQueries({queryKey}),
  });
  const failed = Boolean(check.error) || outcome === 'check_failed';
  return (
    <>
      {paused && (
        <div className="close-warning" data-mail-paused="" style={{fontSize: 13, margin: '0 0 1rem'}}>
          <p style={{margin: '0 0 .5rem'}} dangerouslySetInnerHTML={richHtml(msg('reminder-settings-mail-paused', emailSettingsLink(msg)))} />
          {/* aria-disabled, not disabled, so the button keeps focus while the wiki is asked. */}
          <button type="button" className="btn-small" aria-disabled={check.isPending || undefined}
            onClick={() => { if (!check.isPending) check.mutate(); }}>{msg('reminder-settings-mail-check')}</button>
        </div>
      )}
      {/* Outside the box: it stays when the box goes, so "it worked" is still read out. */}
      <p role="status" data-mail-check={outcome ?? ''} className="muted" style={{fontSize: 13, margin: outcome === 'resumed' || outcome === 'still_paused' ? '0 0 1rem' : 0}}>
        {outcome === 'resumed' ? msg('reminder-settings-mail-check-resumed')
          : outcome === 'still_paused' ? msg('reminder-settings-mail-check-still-paused') : ''}
      </p>
      {failed && !check.isPending && (
        <p className="error" role="alert" style={{fontSize: 13, margin: '0 0 1rem'}}>{maintenanceCopy(msg, check.error) ?? msg('reminder-settings-mail-check-failed')}</p>
      )}
    </>
  );
}

function ConsultationSettings({item, csrfToken, mailPaused}: {item: Consultation; csrfToken: string; mailPaused: boolean}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const [saved, setSaved] = useState(false);
  const queryKey = reminderSettingsQuery().queryKey;
  const save = useMutation({
    mutationFn: (settings: Settings) => putReminderSettings(item.slug, {settings}, csrfToken),
    onMutate: () => setSaved(false),
    onSuccess: (stored) => {
      // The server's answer is what is stored; the page shows that, not what was clicked.
      queryClient.setQueryData(queryKey, (current) => current && {
        ...current,
        consultations: current.consultations.map((other) => (other.slug === stored.slug ? stored : other)),
      });
      setSaved(true);
    },
    // A failed request may still have been stored: ask again, so the ticks show what is true.
    onError: () => void queryClient.invalidateQueries({queryKey}),
  });
  const channels = channelLabels(msg, mailPaused);
  const types = typeLabels(msg);
  const id = (part: string) => `reminders-${item.slug}-${part}`;

  function toggle(channel: Channel, type: ReminderType, on: boolean) {
    if (save.isPending) return;
    save.mutate({...item.settings, [channel]: {...item.settings[channel], [type]: on}});
  }

  return (
    <section style={{margin: '0 0 1.5rem'}} aria-labelledby={id('title')}>
      <h2 id={id('title')} style={{fontSize: 17, fontWeight: 600, margin: '0 0 .5rem'}}>
        <InternalLink href={`/c/${encodeURIComponent(item.slug)}`} style={{color: 'var(--ink)'}}>{item.title}</InternalLink>
      </h2>
      <table style={{borderCollapse: 'collapse', fontSize: 14}}>
        <thead>
          <tr>
            <th scope="col" style={{textAlign: 'start', fontWeight: 500, padding: '.25rem 1rem .25rem 0'}}>{msg('reminder-settings-col-reminder')}</th>
            {CHANNELS.map((channel) => (
              <th key={channel} id={id(channel)} scope="col" style={{fontWeight: 500, padding: '.25rem .75rem'}}>{channels[channel]}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {TYPES.map((type) => (
            <tr key={type}>
              <th id={id(type)} scope="row" style={{textAlign: 'start', fontWeight: 400, padding: '.25rem 1rem .25rem 0'}}>{types[type]}</th>
              {CHANNELS.map((channel) => (
                <td key={channel} style={{textAlign: 'center', padding: '.25rem .75rem'}}>
                  {/* aria-disabled, not disabled, so the box keeps focus while its change is saved. */}
                  <input type="checkbox" aria-labelledby={`${id('title')} ${id(type)} ${id(channel)}`}
                    data-paused={channel === 'email' && mailPaused ? '' : undefined}
                    aria-disabled={save.isPending || undefined}
                    checked={item.settings[channel][type]}
                    onChange={(event) => toggle(channel, type, event.target.checked)} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p role="status" className="muted" style={{fontSize: 13, minHeight: '1.4em', margin: '.25rem 0 0'}}>{saved && !save.isPending ? msg('reminder-settings-saved') : ''}</p>
      {save.error && <p className="error" role="alert" style={{fontSize: 13, margin: '.25rem 0 0'}}>{maintenanceCopy(msg, save.error) ?? msg('reminder-settings-save-failed')}</p>}
    </section>
  );
}
