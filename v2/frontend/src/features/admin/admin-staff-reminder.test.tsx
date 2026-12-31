import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {afterEach, expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminStaffReminder} from './admin-staff-reminder';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';

type State = components['schemas']['StaffReminderResponse']['data'];
type Run = components['schemas']['StaffReminderDryRunResponse']['data'];

const STATE_URL = new URL('/api/v1/admin/conversations/7/reminder-dry-run', globalThis.location.origin).toString();
const RUN_URL = new URL('/api/v1/admin/conversations/7/reminder-dry-runs', globalThis.location.origin).toString();
const SEND_URL = new URL('/api/v1/admin/conversations/7/reminder-staff-sends', globalThis.location.origin).toString();

afterEach(() => { vi.unstubAllGlobals(); });

const state: State = {
  wiki: 'nlwiki', wikiHost: 'nl.wikipedia.org', automatedSendApproved: false, sendAvailable: true,
  reminderTypes: ['phase_opened', 'phase_closing', 'results'],
  counts: {phase_opened: {email: 2, talk: 1}, phase_closing: {email: 2, talk: 1}, results: {email: 1, talk: 0}},
};

const run: Run = {reminderId: 3, rows: [
  {username: 'Organizer', channel: 'email', status: 'dry_run', reason: null, errorCode: null},
  {username: 'Organizer', channel: 'talk', status: 'not_sent_limit', reason: null, errorCode: null},
  {username: 'Moderator', channel: 'email', status: 'failed', reason: 'nobots', errorCode: null},
  {username: 'Site admin', channel: 'email', status: 'combined', reason: null, errorCode: null},
]};

function serve(reply: () => Response = () => HttpResponse.json({data: run}), seen: unknown[] = []) {
  server.use(
    http.get(STATE_URL, () => HttpResponse.json({data: state})),
    http.post(RUN_URL, async ({request}) => {
      seen.push(await request.json());
      return reply();
    }),
  );
  return seen;
}

async function renderOpen(stateData: State = state, locale = 'en') {
  server.use(http.get(STATE_URL, () => HttpResponse.json({data: stateData})));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale={locale}><AdminStaffReminder conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  const summary = locale === 'qqx' ? '(admin-staff-reminder-summary)' : 'Dry run or send to staff';
  const details = (await screen.findByText(summary, {selector: 'summary'})).closest('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
}

test('warns with the counts per channel and the bot approval before the dry run', async () => {
  serve();
  await renderOpen();
  expect(await screen.findByText('Staff who opted in: wiki-mail 2, talk page 1.')).toBeTruthy();
  expect(screen.getByText('The bot is not approved for automatic sends on nl.wikipedia.org.')).toBeTruthy();
  expect(screen.getAllByRole('option').map((o) => o.textContent))
    .toEqual(['Phase opened', 'Phase closing soon', 'Results']);
  expect(screen.queryByRole('table')).toBeNull();
});

test('the counts follow the chosen message type', async () => {
  serve();
  await renderOpen();
  const counts = (email: number, talk: number) => screen.queryByText(
    (_, node) => node?.tagName === 'P' && node.textContent === testMessages['admin-staff-reminder-counts']!
      .replace('$1', String(email)).replace('$2', String(talk)));
  await screen.findByRole('combobox');
  expect(counts(2, 1)).not.toBeNull();
  fireEvent.change(screen.getByRole('combobox'), {target: {value: 'results'}});
  expect(counts(1, 0)).not.toBeNull();
  expect(counts(2, 1)).toBeNull();
});

test('runs the chosen message and lists each person and channel with what would happen', async () => {
  const seen = serve();
  await renderOpen();
  fireEvent.change(await screen.findByRole('combobox', {name: 'Message'}), {target: {value: 'results'}});
  fireEvent.click(screen.getByRole('button', {name: 'Dry run'}));
  const table = await screen.findByRole('table');
  expect(seen).toEqual([{reminderType: 'results'}]);
  const rows = within(table).getAllByRole('row').slice(1).map((row) =>
    within(row).getAllByRole('cell').map((cell) => cell.textContent));
  expect(rows).toEqual([
    ['Organizer', 'Wiki-mail', 'Would send'],
    ['Organizer', 'Talk page', 'Held back: daily limit'],
    ['Moderator', 'Wiki-mail', 'Not sent: the talk page asks bots not to post there.'],
    ['Site admin', 'Wiki-mail', 'Combined with another reminder'],
  ]);
});

test('offers no button when no staff member joined and ticked a channel', async () => {
  serve();
  const none = {email: 0, talk: 0};
  await renderOpen({...state, counts: {phase_opened: none, phase_closing: none, results: none}});
  expect(await screen.findByText('No staff member joined and ticked a channel.')).toBeTruthy();
  expect(screen.queryByRole('button', {name: 'Dry run'})).toBeNull();
});

test('says so when no message is due', async () => {
  serve();
  await renderOpen({...state, reminderTypes: [], counts: {}});
  expect(await screen.findByText('No reminder is due for this consultation now.')).toBeTruthy();
  expect(screen.queryByRole('button', {name: 'Dry run'})).toBeNull();
});

test('the fold and the button have different names, and the button points at the warning', async () => {
  serve();
  await renderOpen();
  const button = await screen.findByRole('button', {name: 'Dry run'});
  expect(screen.getByText('Dry run or send to staff', {selector: 'summary'})).toBeTruthy();
  expect(button.getAttribute('aria-describedby')).toBeTruthy();
  expect(document.getElementById(button.getAttribute('aria-describedby')!)?.textContent)
    .toContain('Staff who opted in: wiki-mail 2, talk page 1.');
});

test('keeps each message type\'s result while another type is chosen', async () => {
  serve();
  await renderOpen();
  fireEvent.click(await screen.findByRole('button', {name: 'Dry run'}));
  expect(await screen.findByRole('table', {name: 'Phase opened'})).toBeTruthy();
  const select = screen.getByRole('combobox', {name: 'Message'});
  fireEvent.change(select, {target: {value: 'phase_closing'}});
  expect(screen.queryByRole('table')).toBeNull();
  fireEvent.change(select, {target: {value: 'phase_opened'}});
  expect(screen.getByRole('table', {name: 'Phase opened'})).toBeTruthy();
});

test.each([
  ['reminder_exists', 'Not run: this message was already recorded for this consultation today. Try again tomorrow (UTC).'],
  ['batch_busy', 'Not run: another reminder run is in progress. Try again in a few minutes.'],
  ['unknown_wiki', "Not run: the bot does not know this consultation's wiki."],
  ['not_due', 'No reminder is due for this consultation now.'],
  ['no_recipients', 'No staff member joined and ticked a channel.'],
  ['reminders_paused', 'Not run: reminders are paused on the server.'],
])('a %s refusal is shown in the console\'s words', async (code, text) => {
  serve(() => HttpResponse.json({error: {code, message: 'server text'}}, {status: 409}));
  await renderOpen();
  fireEvent.click(await screen.findByRole('button', {name: 'Dry run'}));
  expect(await screen.findByText(text)).toBeTruthy();
});

// ── Send for real (#576 part a). Keys and structure only, under qqx. ──────────

/** Serve the real send; returns the bodies it was sent. */
function serveSend(reply: () => Response) {
  const sent: unknown[] = [];
  server.use(http.post(SEND_URL, async ({request}) => {
    sent.push(await request.json());
    return reply();
  }));
  return sent;
}

const sentRun: Run = {reminderId: 4, rows: [
  {username: 'Organizer', channel: 'email', status: 'sent', reason: null, errorCode: null},
  {username: 'Organizer', channel: 'talk', status: 'failed', reason: 'nobots', errorCode: null},
  {username: 'Moderator', channel: 'email', status: 'delayed_not_emailable', reason: null, errorCode: null},
]};

test('the confirm step gives the counts per channel, and declining sends nothing', async () => {
  const dryRuns = serve();
  const sent = serveSend(() => HttpResponse.json({data: sentRun}));
  const confirm = vi.fn(() => false);
  vi.stubGlobal('confirm', confirm);
  await renderOpen(state, 'qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(admin-staff-reminder-send-btn)'}));
  expect(confirm.mock.calls).toEqual([['(admin-staff-reminder-send-confirm: 2, 1, nl.wikipedia.org)']]);
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(sent).toEqual([]);
  expect(dryRuns).toEqual([]);
  expect(screen.queryByRole('table')).toBeNull();
});

test('once confirmed, the send carries the type and the counts that were shown', async () => {
  serve();
  const sent = serveSend(() => HttpResponse.json({data: sentRun}));
  vi.stubGlobal('confirm', vi.fn(() => true));
  await renderOpen(state, 'qqx');
  fireEvent.change(await screen.findByRole('combobox'), {target: {value: 'phase_closing'}});
  fireEvent.click(screen.getByRole('button', {name: '(admin-staff-reminder-send-btn)'}));
  const table = await screen.findByRole('table');
  expect(sent).toEqual([{reminderType: 'phase_closing', confirmedCounts: {email: 2, talk: 1}}]);
  const statuses = within(table).getAllByRole('row').slice(1).map((row) =>
    within(row).getAllByRole('cell').map((cell) => cell.textContent));
  expect(statuses).toEqual([
    ['Organizer', '(admin-reminder-test-channel-email)', '(admin-staff-reminder-outcome-sent)'],
    ['Organizer', '(admin-reminder-test-channel-talk)', '(admin-reminder-test-failed-nobots)'],
    ['Moderator', '(admin-reminder-test-channel-email)', '(admin-staff-reminder-outcome-delayed)'],
  ]);
});

test('the send button is a button of its own, not the form\'s submit, and points at the counts', async () => {
  serve();
  await renderOpen(state, 'qqx');
  const send = await screen.findByRole('button', {name: '(admin-staff-reminder-send-btn)'});
  const dryRun = screen.getByRole('button', {name: '(admin-staff-reminder-btn)'});
  expect(send.getAttribute('type')).toBe('button');
  expect(dryRun.getAttribute('type')).toBe('submit');
  expect(document.getElementById(send.getAttribute('aria-describedby')!)?.textContent)
    .toContain('(admin-staff-reminder-counts: 2, 1)');
});

test('where sending is not set up there is no send button, and the page says so', async () => {
  serve();
  await renderOpen({...state, sendAvailable: false}, 'qqx');
  expect(await screen.findByText('(admin-staff-reminder-send-unavailable)')).toBeTruthy();
  expect(screen.queryByRole('button', {name: '(admin-staff-reminder-send-btn)'})).toBeNull();
  expect(screen.getByRole('button', {name: '(admin-staff-reminder-btn)'})).toBeTruthy();
});

test('no send button when no staff member opted in', async () => {
  serve();
  const none = {email: 0, talk: 0};
  await renderOpen({...state, counts: {phase_opened: none, phase_closing: none, results: none}}, 'qqx');
  expect(await screen.findByText('(admin-staff-reminder-empty)')).toBeTruthy();
  expect(screen.queryByRole('button', {name: '(admin-staff-reminder-send-btn)'})).toBeNull();
});

test.each([
  ['counts_changed', '(admin-staff-reminder-counts-changed)'],
  ['send_unavailable', '(admin-staff-reminder-send-unavailable)'],
  ['reminders_paused', '(admin-staff-reminder-paused)'],
  ['reminder_exists', '(admin-staff-reminder-exists)'],
  ['batch_busy', '(admin-staff-reminder-busy)'],
])('a %s refusal of the send is shown with its own message', async (code, key) => {
  serve();
  serveSend(() => HttpResponse.json({error: {code, message: 'server text'}}, {status: 409}));
  vi.stubGlobal('confirm', vi.fn(() => true));
  await renderOpen(state, 'qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(admin-staff-reminder-send-btn)'}));
  expect(await screen.findByText(key, {selector: 'p.admin-error'})).toBeTruthy();
  expect(screen.queryByRole('table')).toBeNull();
});
