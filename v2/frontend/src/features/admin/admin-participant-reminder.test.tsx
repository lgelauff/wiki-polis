import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminParticipantReminder} from './admin-participant-reminder';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';

// Rendered in qqx, so every text is its message key with its parameters: the tests check
// which message is shown and with what numbers, never its wording.

type State = components['schemas']['ParticipantRemindersResponse']['data'];

const url = (path: string) => new URL(`/api/v1/admin/conversations/7/${path}`, globalThis.location.origin).toString();
const STATE_URL = url('participant-reminders');
const RUN_URL = url('participant-reminders/:reminderId/runs');

const state: State = {
  wiki: 'nlwiki', wikiHost: 'nl.wikipedia.org', automatedSendApproved: false,
  today: '2026-12-10', lastDay: '2027-01-10',
  reminderTypes: ['phase_opened', 'phase_closing'],
  counts: {phase_opened: {email: 2, talk: 1}, phase_closing: {email: 4, talk: 0}},
  emailCap: 3, emailRoomToday: 1,
  reminders: [],
};

const listed: State['reminders'] = [
  {reminderId: 11, reminderType: 'phase_opened', sendDay: '2026-12-10', handled: true, outcomes: [
    {channel: 'email', status: 'dry_run', count: 2},
    {channel: 'email', status: 'not_sent_limit', count: 1},
    {channel: 'talk', status: 'failed', count: 1},
  ]},
  {reminderId: 12, reminderType: 'phase_closing', sendDay: '2026-12-10', handled: false, outcomes: []},
  {reminderId: 13, reminderType: 'phase_closing', sendDay: '2026-12-12', handled: false, outcomes: []},
  {reminderId: 14, reminderType: 'phase_opened', sendDay: '2026-12-09', handled: true, outcomes: []},
];

function serve(stateData: State = state, reply: () => Response = () => HttpResponse.json({data: {reminderId: 21, reminderType: 'phase_opened', sendDay: '2026-12-10'}})) {
  const seen: {queued: unknown[]; ran: string[]; reads: number} = {queued: [], ran: [], reads: 0};
  server.use(
    http.get(STATE_URL, () => { seen.reads += 1; return HttpResponse.json({data: stateData}); }),
    http.post(STATE_URL, async ({request}) => {
      seen.queued.push({body: await request.json(), csrf: request.headers.get('X-CSRFToken')});
      return reply();
    }),
    http.post(RUN_URL, ({params}) => {
      seen.ran.push(String(params.reminderId));
      return reply();
    }),
  );
  return seen;
}

async function renderOpen() {
  const {container} = render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale="qqx"><AdminParticipantReminder conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  const details = (await screen.findByText('(admin-participant-reminder-summary)', {selector: 'summary'})).closest('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  await screen.findByText('(admin-participant-reminder-dry-run)');
  return container;
}

const warning = (container: HTMLElement, name: string) => container.querySelector(`[data-warning="${name}"]`)?.textContent ?? null;

test('nothing is read until the section is opened', async () => {
  const seen = serve();
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale="qqx"><AdminParticipantReminder conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  await screen.findByText('(admin-participant-reminder-summary)', {selector: 'summary'});
  expect(seen.reads).toBe(0);
  expect(screen.queryByRole('combobox')).toBeNull();
});

test('warns before queueing: counts per channel, wiki-mails over the cap, and a wiki where the bot is not approved', async () => {
  serve();
  const container = await renderOpen();
  expect(warning(container, 'counts')).toBe('(admin-participant-reminder-counts: 2, 1)');
  // Today one more wiki-mail fits under the cap, and two participants asked for one.
  expect(warning(container, 'over-cap')).toBe('(admin-participant-reminder-over-cap: 1)');
  expect(warning(container, 'wiki')).toBe('(admin-participant-reminder-not-approved: nl.wikipedia.org)');
  const button = screen.getByRole('button', {name: '(admin-participant-reminder-queue-btn)'});
  const described = document.getElementById(button.getAttribute('aria-describedby')!)!;
  expect(described.querySelectorAll('[data-warning]').length).toBe(3);
});

test('the counts follow the message type, and the cap follows the day', async () => {
  serve();
  const container = await renderOpen();
  const [type] = screen.getAllByRole('combobox');
  expect(within(type!).getAllByRole('option').map((option) => (option as HTMLOptionElement).value))
    .toEqual(['phase_opened', 'phase_closing']);
  fireEvent.change(type!, {target: {value: 'phase_closing'}});
  expect(warning(container, 'counts')).toBe('(admin-participant-reminder-counts: 4, 0)');
  expect(warning(container, 'over-cap')).toBe('(admin-participant-reminder-over-cap: 3)');
  // A later day has the whole cap: three fit, one is over.
  const day = container.querySelector('input[type="date"]') as HTMLInputElement;
  expect([day.value, day.min, day.max]).toEqual(['2026-12-10', '2026-12-10', '2027-01-10']);
  fireEvent.change(day, {target: {value: '2026-12-12'}});
  expect(warning(container, 'over-cap')).toBe('(admin-participant-reminder-over-cap: 1)');
  fireEvent.change(type!, {target: {value: 'phase_opened'}});
  expect(warning(container, 'over-cap')).toBeNull();
});

test('offers the unanswered-items reminder when it is due, under its own label', async () => {
  serve({...state, reminderTypes: ['phase_opened', 'unanswered'],
    counts: {phase_opened: {email: 2, talk: 1}, unanswered: {email: 0, talk: 1}}});
  const container = await renderOpen();
  const [type] = screen.getAllByRole('combobox');
  const options = within(type!).getAllByRole('option') as HTMLOptionElement[];
  expect(options.map((option) => [option.value, option.textContent])).toEqual([
    ['phase_opened', '(admin-staff-reminder-type-phase-opened)'],
    ['unanswered', '(admin-participant-reminder-type-unanswered)'],
  ]);
  fireEvent.change(type!, {target: {value: 'unanswered'}});
  expect(warning(container, 'counts')).toBe('(admin-participant-reminder-counts: 0, 1)');
});

test('says so when the bot is approved on the wiki', async () => {
  serve({...state, automatedSendApproved: true});
  const container = await renderOpen();
  expect(warning(container, 'wiki')).toBe('(admin-staff-reminder-approved: nl.wikipedia.org)');
});

test('offers no form when no message is due', async () => {
  serve({...state, reminderTypes: [], counts: {}});
  await renderOpen();
  expect(screen.getByText('(admin-staff-reminder-not-due)')).toBeTruthy();
  expect(screen.queryByRole('button', {name: '(admin-participant-reminder-queue-btn)'})).toBeNull();
});

test('queues the chosen type and day only after the confirmation, and reads the list again', async () => {
  const seen = serve();
  const container = await renderOpen();
  const confirm = vi.spyOn(globalThis, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  fireEvent.change(container.querySelector('input[type="date"]')!, {target: {value: '2026-12-12'}});
  const button = screen.getByRole('button', {name: '(admin-participant-reminder-queue-btn)'});
  fireEvent.click(button);
  expect(confirm).toHaveBeenLastCalledWith('(admin-participant-reminder-confirm: 2026-12-12, 2, 1)');
  expect(seen.queued).toEqual([]);
  const reads = seen.reads;
  fireEvent.click(button);
  await waitFor(() => expect(seen.queued).toEqual([
    {body: {reminderType: 'phase_opened', sendDay: '2026-12-12'}, csrf: 'test-csrf-token'}]));
  await waitFor(() => expect(seen.reads).toBeGreaterThan(reads));
});

test('lists each reminder with counts per channel and outcome, and no person', async () => {
  serve({...state, reminders: listed});
  await renderOpen();
  const table = screen.getByRole('table', {name: '(admin-participant-reminder-heading)'});
  expect(within(table).getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
    '(admin-staff-reminder-label-type)', '(admin-participant-reminder-th-day)', '(admin-th-status)', '(admin-th-actions)']);
  const rows = within(table).getAllByRole('row').slice(1);
  expect(rows.map((row) => within(row).getAllByRole('cell').slice(0, 2).map((cell) => cell.textContent))).toEqual([
    ['(admin-staff-reminder-type-phase-opened)', '2026-12-10'],
    ['(admin-staff-reminder-type-phase-closing)', '2026-12-10'],
    ['(admin-staff-reminder-type-phase-closing)', '2026-12-12'],
    ['(admin-staff-reminder-type-phase-opened)', '2026-12-09'],
  ]);
  expect(within(rows[0]!).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    '(admin-participant-reminder-outcome: (admin-reminder-test-channel-email), (admin-staff-reminder-outcome-dry-run), 2)',
    '(admin-participant-reminder-outcome: (admin-reminder-test-channel-email), (admin-staff-reminder-outcome-limit), 1)',
    '(admin-participant-reminder-outcome: (admin-reminder-test-channel-talk), (admin-participant-reminder-outcome-failed), 1)',
  ]);
  const status = (row: HTMLElement) => within(row).getAllByRole('cell')[2]!.textContent;
  expect(rows.slice(1).map(status)).toEqual([
    '(admin-participant-reminder-waiting)', '(admin-participant-reminder-waiting)', '(admin-participant-reminder-nobody)']);
  // By hand: only a reminder whose day has come and that a run has not finished.
  const runnable = rows.map((row) => within(row).queryByRole('button', {name: '(admin-participant-reminder-run-btn)'}) !== null);
  expect(runnable).toEqual([false, true, false, false]);
});

test('runs a waiting reminder by hand and reads the list again', async () => {
  const seen = serve({...state, reminders: listed}, () => HttpResponse.json({data: {
    reminderId: 12, reminderType: 'phase_closing', sendDay: '2026-12-10', outcomes: []}}));
  await renderOpen();
  const reads = seen.reads;
  fireEvent.click(screen.getByRole('button', {name: '(admin-participant-reminder-run-btn)'}));
  await waitFor(() => expect(seen.ran).toEqual(['12']));
  await waitFor(() => expect(seen.reads).toBeGreaterThan(reads));
});

test.each([
  ['reminder_exists', 'admin-participant-reminder-exists'],
  ['day_not_allowed', 'admin-participant-reminder-day-not-allowed'],
  ['reminders_paused', 'admin-staff-reminder-paused'],
  ['unknown_wiki', 'admin-staff-reminder-unknown-wiki'],
  ['not_due', 'admin-staff-reminder-not-due'],
  ['something_else', 'adminconv-command-failed'],
])('a %s refusal of the queue shows %s', async (code, key) => {
  serve({...state, reminders: listed}, () => HttpResponse.json({error: {code, message: 'server text'}}, {status: 409}));
  await renderOpen();
  vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  fireEvent.click(screen.getByRole('button', {name: '(admin-participant-reminder-queue-btn)'}));
  const shown = await screen.findByText(`(${key})`, {selector: '.admin-error'});
  expect(shown.textContent).not.toContain('server text');
});

test.each([
  ['not_yet', 'admin-participant-reminder-not-yet'],
  ['batch_busy', 'admin-staff-reminder-busy'],
])('a %s refusal of a run by hand shows %s', async (code, key) => {
  serve({...state, reminders: listed}, () => HttpResponse.json({error: {code, message: 'server text'}}, {status: 409}));
  await renderOpen();
  fireEvent.click(screen.getByRole('button', {name: '(admin-participant-reminder-run-btn)'}));
  expect(await screen.findByText(`(${key})`, {selector: '.admin-error'})).toBeTruthy();
});
