import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

type Consultation = components['schemas']['ReminderSettingsConsultation'];
type Settings = components['schemas']['ReminderSettings'];
type CheckOutcome = components['schemas']['ReminderMailCheckResponse']['data']['outcome'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const off = {phase_opened: false, phase_closing: false, results: false, unanswered: false};
const on = {phase_opened: true, phase_closing: true, results: true, unanswered: false};

const strategy: Consultation = {slug: 'community-strategy', title: 'Community strategy', settings: {email: on, talk: off}};
const budget: Consultation = {slug: 'budget', title: 'Budget round', settings: {email: off, talk: {...off, results: true}}};

function session(state: 'authenticated' | 'voucher' | 'anonymous', emailable = true) {
  server.use(http.get(url('/api/v1/session'), () => HttpResponse.json({data: {
    state,
    user: state === 'authenticated' ? {username: 'Example editor', emailable} : null,
    voucherConsultation: state === 'voucher' ? {slug: 'budget', title: 'Budget round'} : null,
    logoutNotice: null,
    capabilities: {administerSite: false},
    maintenance: false,
    csrfToken: 'test-csrf-token',
    developerLogins: [],
    gitVersion: 'test-version',
    locales: {current: 'en', available: [{code: 'en', name: 'English'}]},
    links: {login: '/login', logout: '/logout'},
  }})));
}

/** Serves the list, and stores each PUT the way the server does: the answer is what was sent.
 *  `mailPaused` is the person's wiki-mail pause as the server holds it; a test may change it. */
function serve(consultations: Consultation[], reply?: () => Response, mailPaused = false) {
  const stored = new Map(consultations.map((item) => [item.slug, item]));
  const puts: Array<{slug: string; body: unknown; csrf: string | null}> = [];
  const pause = {on: mailPaused};
  let reads = 0;
  server.use(
    http.get(url('/api/v1/reminder-settings'), () => {
      reads += 1;
      return HttpResponse.json({data: {consultations: [...stored.values()], mailPaused: pause.on, unansweredThreshold: 5}});
    }),
    http.put(url('/api/v1/reminder-settings/:slug'), async ({request, params}) => {
      const slug = String(params.slug);
      const body = await request.json() as {settings: Settings};
      puts.push({slug, body, csrf: request.headers.get('X-CSRFToken')});
      if (reply) return reply();
      const item = {...stored.get(slug)!, settings: body.settings};
      stored.set(slug, item);
      return HttpResponse.json({data: item});
    }),
  );
  return {puts, reads: () => reads, pause};
}

/** Serves "check again": records each call and answers with the outcome, or with `reply`. */
function serveCheck(answer: CheckOutcome | (() => Response)) {
  const checks: Array<{body: string; csrf: string | null}> = [];
  server.use(http.post(url('/api/v1/reminder-mail-check'), async ({request}) => {
    checks.push({body: await request.text(), csrf: request.headers.get('X-CSRFToken')});
    return typeof answer === 'function' ? answer() : HttpResponse.json({data: {outcome: answer}});
  }));
  return checks;
}

const pausedBox = () => document.querySelector('[data-mail-paused]');
const pausedTicks = () => [...document.querySelectorAll<HTMLInputElement>('input[data-paused]')];
const checkButton = () => screen.getByRole('button', {name: testMessages['reminder-settings-mail-check']!});
const checkStatus = () => document.querySelector('[data-mail-check]');

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/reminders']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

const TYPE_KEYS = {
  phase_opened: 'reminder-settings-type-phase-opened',
  phase_closing: 'reminder-settings-type-phase-closing',
  results: 'reminder-settings-type-results',
  unanswered: 'reminder-settings-type-unanswered',
} as const;
const CHANNEL_KEYS = {email: 'reminder-settings-col-email', talk: 'reminder-settings-col-talk'} as const;

/** The box for one consultation, message type and channel, found by the name a screen reader
 *  announces: the three labels it points at. */
function box(item: Consultation, type: keyof typeof TYPE_KEYS, channel: keyof typeof CHANNEL_KEYS, paused = false) {
  const header = paused && channel === 'email' ? 'reminder-settings-col-email-paused' : CHANNEL_KEYS[channel];
  return screen.getByRole<HTMLInputElement>('checkbox', {
    name: `${item.title} ${testMessages[TYPE_KEYS[type]]!} ${testMessages[header]!}`,
  });
}

test('under qqx, the reminder settings page carries no English but the consultation titles', async () => {
  renderAsQqx();
  serve([strategy, budget]);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(untranslatedCopy([document.querySelector('.container')], ['Community strategy', 'Budget round'])).toEqual([]);
});

test('each consultation shows one box per message type and channel, ticked as stored', async () => {
  serve([strategy, budget]);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(screen.getAllByRole('checkbox')).toHaveLength(16);
  for (const item of [strategy, budget]) {
    for (const type of ['phase_opened', 'phase_closing', 'results', 'unanswered'] as const) {
      for (const channel of ['email', 'talk'] as const) {
        expect(box(item, type, channel).checked).toBe(item.settings[channel][type]);
      }
    }
  }
});

test('a tick saves that consultation only, with every choice and the CSRF token, and shows what the server stored', async () => {
  const {puts} = serve([strategy, budget]);
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(box(budget, 'phase_opened', 'talk'));
  await waitFor(() => expect(box(budget, 'phase_opened', 'talk').checked).toBe(true));
  expect(puts).toEqual([{
    slug: 'budget', csrf: 'test-csrf-token',
    body: {settings: {email: off, talk: {phase_opened: true, phase_closing: false, results: true, unanswered: false}}},
  }]);
  expect(await screen.findByText(testMessages['reminder-settings-saved']!)).toBeTruthy();
  // The other consultation is untouched.
  expect(box(strategy, 'phase_opened', 'email').checked).toBe(true);
});

test('the unanswered-items reminder has its own box per channel, saved on its own, and a line that explains it', async () => {
  const {puts} = serve([strategy]);
  renderPage();
  await screen.findAllByRole('checkbox');
  // Off on both channels although wiki-mail is on for every other type: it is never
  // switched on with the others.
  expect(box(strategy, 'unanswered', 'email').checked).toBe(false);
  expect(box(strategy, 'unanswered', 'talk').checked).toBe(false);
  expect(document.querySelector('[data-unanswered-help]')).not.toBeNull();
  fireEvent.click(box(strategy, 'unanswered', 'talk'));
  await waitFor(() => expect(box(strategy, 'unanswered', 'talk').checked).toBe(true));
  expect(puts).toEqual([{
    slug: 'community-strategy', csrf: 'test-csrf-token',
    body: {settings: {email: on, talk: {...off, unanswered: true}}},
  }]);
  // The wiki-mail box of the same reminder did not move with it.
  expect(box(strategy, 'unanswered', 'email').checked).toBe(false);
});

test('a refused save says so, keeps the stored tick and reads the settings again', async () => {
  const {puts, reads} = serve([strategy], () => HttpResponse.json(
    {error: {code: 'not_found', message: 'Not found'}}, {status: 404}));
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(box(strategy, 'results', 'email'));
  expect((await screen.findByRole('alert')).textContent).toBe(testMessages['reminder-settings-save-failed']);
  expect(puts).toHaveLength(1);
  await waitFor(() => expect(reads()).toBe(2));
  expect(box(strategy, 'results', 'email').checked).toBe(true);
});

test('wiki-mail switched on for an account that cannot receive it gets a warning, and the boxes stay usable', async () => {
  session('authenticated', false);
  const {puts} = serve([budget]);
  renderPage();
  await screen.findAllByRole('checkbox');
  const warning = () => document.querySelector('.close-warning');
  expect(warning()).toBeNull();                      // no wiki-mail reminder is on yet
  fireEvent.click(box(budget, 'results', 'email'));
  await waitFor(() => expect(warning()).not.toBeNull());
  expect(warning()!.querySelector('a')?.getAttribute('href')).toContain('Special:Preferences');
  expect(puts).toHaveLength(1);
  expect(box(budget, 'results', 'email').disabled).toBe(false);
});

test('an account that can receive wiki-mail gets no warning', async () => {
  serve([strategy]);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(document.querySelector('.close-warning')).toBeNull();
});

test('someone who joined nothing sees the empty line and no boxes', async () => {
  serve([]);
  renderPage();
  expect(await screen.findByText(testMessages['reminder-settings-empty']!)).toBeTruthy();
  expect(screen.queryAllByRole('checkbox')).toEqual([]);
});

test('an access-code account is told it gets no reminders, and its settings are never asked for', async () => {
  session('voucher');
  const {reads} = serve([strategy]);
  renderPage();
  expect(await screen.findByText(testMessages['reminder-settings-voucher']!)).toBeTruthy();
  expect(screen.queryAllByRole('checkbox')).toEqual([]);
  expect(reads()).toBe(0);
});

test('a visitor who is not logged in gets the login prompt, and no settings are asked for', async () => {
  session('anonymous');
  const {reads} = serve([strategy]);
  renderPage();
  expect(await screen.findByRole('heading', {level: 1, name: testMessages['login-prompt-heading']!})).toBeTruthy();
  expect(screen.queryAllByRole('checkbox')).toEqual([]);
  expect(reads()).toBe(0);
});

test('the footer links a logged-in Wikimedia account to the page, and nobody else', async () => {
  serve([strategy]);
  const first = renderPage();
  await screen.findAllByRole('checkbox');
  expect(document.querySelector('footer a[href="/reminders"]')).not.toBeNull();
  first.unmount();
  session('voucher');
  renderPage();
  await screen.findByText(testMessages['reminder-settings-voucher']!);
  expect(document.querySelector('footer a[href="/reminders"]')).toBeNull();
});

// ── Wiki-mail paused, and "check again" (#580) ──────────────────────────────────────────────

test('paused wiki-mail shows the warning with its link and button, marks the wiki-mail boxes only, and locks none', async () => {
  const {puts} = serve([strategy, budget], undefined, true);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(pausedBox()).not.toBeNull();
  expect(pausedBox()!.querySelector('a')?.getAttribute('href')).toContain('Special:Preferences');
  expect(checkButton()).toBeTruthy();
  // Every wiki-mail box is marked and announced as paused; no talk-page box is.
  expect(pausedTicks()).toHaveLength(8);       // four message types, two consultations
  for (const item of [strategy, budget]) {
    for (const type of ['phase_opened', 'phase_closing', 'results'] as const) {
      const mail = box(item, type, 'email', true);
      expect(mail.hasAttribute('data-paused')).toBe(true);
      expect(mail.checked).toBe(item.settings.email[type]);          // the choice is kept
      expect(mail.disabled).toBe(false);
      expect(box(item, type, 'talk').hasAttribute('data-paused')).toBe(false);
    }
  }
  // A paused person can still switch a wiki-mail reminder off.
  fireEvent.click(box(strategy, 'results', 'email', true));
  await waitFor(() => expect(box(strategy, 'results', 'email', true).checked).toBe(false));
  expect(puts).toHaveLength(1);
});

test('under qqx, the paused warning and each answer of the check carry no English', async () => {
  renderAsQqx();
  serve([strategy], undefined, true);
  serveCheck('still_paused');
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(pausedBox()!.querySelector('button')!);
  await waitFor(() => expect(checkStatus()!.getAttribute('data-mail-check')).toBe('still_paused'));
  expect(untranslatedCopy([document.querySelector('.container')], ['Community strategy'])).toEqual([]);
});

test('wiki-mail that is not paused shows no pause warning, no button and no marked box', async () => {
  serve([strategy, budget]);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(pausedBox()).toBeNull();
  expect(screen.queryByRole('button', {name: testMessages['reminder-settings-mail-check']!})).toBeNull();
  expect(pausedTicks()).toEqual([]);
});

test('while paused, the pause warning stands in for the cannot-receive warning', async () => {
  session('authenticated', false);
  serve([strategy], undefined, true);
  renderPage();
  await screen.findAllByRole('checkbox');
  expect(document.querySelectorAll('.close-warning')).toHaveLength(1);
  expect(pausedBox()).not.toBeNull();
});

test('check again names nobody, sends the CSRF token, and a resumed pause takes the warning and the marks away', async () => {
  serve([strategy], undefined, true);
  const checks = serveCheck('resumed');
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(checkButton());
  await waitFor(() => expect(pausedBox()).toBeNull());
  expect(checks).toEqual([{body: '', csrf: 'test-csrf-token'}]);
  expect(pausedTicks()).toEqual([]);
  expect(box(strategy, 'results', 'email').checked).toBe(true);      // the choices are kept
  expect(checkStatus()!.getAttribute('data-mail-check')).toBe('resumed');
  expect(checkStatus()!.textContent).toBe(testMessages['reminder-settings-mail-check-resumed']);
  expect(screen.queryByRole('alert')).toBeNull();
});

test('check again for an account that still cannot receive wiki-mail keeps the warning and says so', async () => {
  serve([strategy], undefined, true);
  const checks = serveCheck('still_paused');
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(checkButton());
  await waitFor(() => expect(checkStatus()!.getAttribute('data-mail-check')).toBe('still_paused'));
  expect(checkStatus()!.textContent).toBe(testMessages['reminder-settings-mail-check-still-paused']);
  expect(checks).toHaveLength(1);
  expect(pausedBox()).not.toBeNull();
  expect(pausedTicks()).toHaveLength(4);
  expect(checkButton()).toBeTruthy();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('a check that could not be made keeps the warning and shows the could-not-check line', async () => {
  serve([strategy], undefined, true);
  serveCheck('check_failed');
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(checkButton());
  expect((await screen.findByRole('alert')).textContent).toBe(testMessages['reminder-settings-mail-check-failed']);
  expect(checkStatus()!.textContent).toBe('');
  expect(pausedBox()).not.toBeNull();
  expect(pausedTicks()).toHaveLength(4);
});

test('a refused check (too many requests) shows the could-not-check line and reads the settings again', async () => {
  const {reads} = serve([strategy], undefined, true);
  serveCheck(() => HttpResponse.json({error: {code: 'rate_limited', message: 'Too many requests'}}, {status: 429}));
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(checkButton());
  expect((await screen.findByRole('alert')).textContent).toBe(testMessages['reminder-settings-mail-check-failed']);
  await waitFor(() => expect(reads()).toBe(2));
  expect(pausedBox()).not.toBeNull();
});

test('a check answered "not paused" (the pause ended elsewhere) takes the warning away without a message', async () => {
  serve([strategy], undefined, true);
  serveCheck('not_paused');
  renderPage();
  await screen.findAllByRole('checkbox');
  fireEvent.click(checkButton());
  await waitFor(() => expect(pausedBox()).toBeNull());
  expect(checkStatus()!.textContent).toBe('');
  expect(screen.queryByRole('alert')).toBeNull();
});
