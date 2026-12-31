import {QueryClientProvider, type QueryClient} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {BrowserRouter, MemoryRouter, useLocation} from 'react-router-dom';
import {beforeEach, expect, test, vi} from 'vitest';

import {consumeLinkedCode, holdLinkedCode, splitLinkedCode, takeLinkedCodeFromAddress} from '../../access-code-link';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';
import {fullPageLoad} from './external-redirect';
import {localeHref} from './legacy-shell';

// The code page, /c/<slug>/v (#368, #454). What the entry API answers is tested on the
// server (tests/test_voucher.py, test_voucher_rate_limits.py, test_codes_out_of_logs.py);
// here: what the page shows for each answer, and where a code may and may not go.

// The address at the moment the page calls the entry API: a linked code must be out of it
// by then. Recorded at the call, not in the network handler, which runs later. The answer
// the page awaits is kept too, so a test can wait for exactly that answer.
const atSend = vi.hoisted(() => ({addresses: [] as string[], answers: [] as Promise<unknown>[]}));
vi.mock('../../api/queries', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/queries')>();
  return {
    ...actual,
    enterAccessCode: (...args: Parameters<typeof actual.enterAccessCode>) => {
      atSend.addresses.push(globalThis.location.href);
      const answer = actual.enterAccessCode(...args);
      atSend.answers.push(answer);
      return answer;
    },
  };
});

// Synthetic codes.
const CODE = 'K7Q2M9X4TBCD';
const SLUG = 'library-hours';
const TITLE = 'Library opening hours';
const PAGE = `/c/${SLUG}/v`;

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const ENTRY = url('/api/v1/conversations/:slug/access-code');

type SessionState = 'anonymous' | 'authenticated' | 'voucher';

function serveSession(state: SessionState = 'anonymous', locales = [{code: 'en', name: 'English'}]) {
  server.use(http.get(url('/api/v1/session'), () => HttpResponse.json({data: {
    state,
    user: state === 'authenticated' ? {username: 'Example editor', emailable: true} : null,
    voucherConsultation: state === 'voucher' ? {slug: 'other-room', title: 'Other room'} : null,
    logoutNotice: null,
    capabilities: {administerSite: false},
    maintenance: false,
    csrfToken: 'test-csrf-token',
    developerLogins: [],
    gitVersion: 'test-version',
    locales: {current: 'en', available: locales},
    links: {login: '/login', logout: '/logout'},
  }})));
}

type Sent = {body: unknown; csrf: string | null; address: string};

const refusal = (code: string, status: number, details?: unknown) => () => HttpResponse.json(
  {error: {code, message: 'Refused.', ...(details === undefined ? {} : {details})}}, {status});
const signedIn = () => HttpResponse.json({data: {links: {conversation: `/c/${SLUG}`}}});

/** Serves the page read and the entry API. Each entry request is recorded; `answers` are
 *  given in turn, the last one for every later request. */
function serveCodePage(...answers: Array<() => Response>): Sent[] {
  const sent: Sent[] = [];
  server.use(
    http.get(ENTRY, () => HttpResponse.json({data: {title: TITLE, links: {conversation: `/c/${SLUG}`}}})),
    http.post(ENTRY, async ({request}) => {
      const address = new URL(request.url);
      sent.push({body: await request.json(), csrf: request.headers.get('X-CSRFToken'), address: address.pathname + address.search});
      return answers[Math.min(sent.length - 1, answers.length - 1)]!();
    }),
  );
  return sent;
}

function RouterLocation() {
  const location = useLocation();
  return <output data-testid="router-location">{`${location.pathname}${location.search}`}</output>;
}

let client: QueryClient;
let pageLoads: string[];
beforeEach(() => {
  atSend.addresses.length = 0;
  atSend.answers.length = 0;
  consumeLinkedCode(PAGE);
  pageLoads = [];
  vi.spyOn(fullPageLoad, 'to').mockImplementation((href) => { pageLoads.push(href); });
});

function renderAt(path: string) {
  client = createQueryClient();
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}><App /><RouterLocation /></MemoryRouter>
    </QueryClientProvider>,
  );
}

/** As the browser opens it: the real address, the real history. */
function renderInBrowserAt(path: string) {
  globalThis.history.replaceState(null, '', path);
  client = createQueryClient();
  return render(
    <QueryClientProvider client={client}>
      <BrowserRouter><App /></BrowserRouter>
    </QueryClientProvider>,
  );
}

const field = () => screen.findByRole<HTMLInputElement>('textbox', {name: testMessages['voucher-page-label']!});

/** Type a code and send the form. Finds the field without its label, so it also works
 *  under qqx. */
async function typeAndSend(code: string) {
  const input = await screen.findByRole<HTMLInputElement>('textbox');
  fireEvent.change(input, {target: {value: code}});
  fireEvent.click(input.form!.querySelector('button[type="submit"]')!);
  return input;
}

/** The router's own location follows a moment after the address. */
const nowhere = (code: string) => waitFor(() => expect(placesHolding(code)).toEqual([]));

/** Everywhere a value could be kept or carried: caches, storage, cookies, links, forms,
 *  the router, the address and the rendered page. */
function placesHolding(code: string, {exceptField = false} = {}): string[] {
  const needle = code.toLowerCase();
  const places: Record<string, string> = {
    'query cache': JSON.stringify(client.getQueryCache().getAll().map((query) => [query.queryKey, query.state.data])),
    'mutation cache': JSON.stringify(client.getMutationCache().getAll().map((mutation) => [mutation.options.mutationKey, mutation.state.variables])),
    localStorage: JSON.stringify({...globalThis.localStorage}),
    sessionStorage: JSON.stringify({...globalThis.sessionStorage}),
    cookies: document.cookie,
    address: globalThis.location.href,
    'history state': JSON.stringify(globalThis.history.state),
    links: [...document.querySelectorAll('a[href]')].map((a) => a.getAttribute('href')).join(' '),
    'form actions': [...document.querySelectorAll('form')].map((form) => form.getAttribute('action') ?? '').join(' '),
    'hidden fields': [...document.querySelectorAll<HTMLInputElement>('input[type="hidden"]')].map((input) => input.value).join(' '),
    'page markup': document.body.innerHTML,
    'visible fields': exceptField ? '' : [...document.querySelectorAll<HTMLInputElement>('input:not([type="hidden"])')].map((input) => input.value).join(' '),
  };
  return Object.entries(places).filter(([, text]) => text.toLowerCase().includes(needle)).map(([name]) => name);
}

// ── The form, in the app's frame ──────────────────────────────────────────────

test('the code page is a page of the app: site header, consultation title, labelled field', async () => {
  serveSession();
  serveCodePage(signedIn);
  renderAt(PAGE);
  const input = await field();
  expect(screen.getByRole('heading', {level: 1, name: TITLE})).toBeVisible();
  expect(screen.getByText(testMessages['voucher-page-intro']!)).toBeVisible();
  expect(screen.getByText(testMessages['voucher-page-hint']!)).toHaveAttribute('id', 'access-code-hint');
  expect(input).toHaveAttribute('aria-describedby', 'access-code-hint');
  expect(input).not.toHaveAttribute('aria-invalid');
  expect(input).toHaveAttribute('autocomplete', 'off');
  // The app's own frame: the header with the way home, the main landmark, the footer.
  const header = document.querySelector('header.site-header')!;
  expect(header.querySelector('a.header-logo')).toHaveAttribute('href', '/');
  expect(document.getElementById('main')).toContainElement(input);
  expect(document.querySelector('footer')).not.toBeNull();
  expect(document.title).toBe(testMessages['voucher-page-doc-title']!.replace('$1', TITLE));
  // Nothing was sent by opening the page.
  expect(atSend.addresses).toEqual([]);
});

test('the language switcher is in the frame and keeps the page', async () => {
  serveSession('anonymous', [{code: 'en', name: 'English'}, {code: 'nl', name: 'Nederlands'}]);
  serveCodePage(signedIn);
  renderAt(`${PAGE}?uselang=en`);
  await field();
  const switcher = screen.getByRole('combobox', {name: testMessages['base-language-label']!});
  expect(switcher.closest('form')).toHaveAttribute('action', PAGE);
});

test('under qqx, the form carries no English', async () => {
  renderAsQqx();
  serveSession();
  serveCodePage(signedIn);
  renderAt(PAGE);
  await screen.findByRole('textbox', {name: '(voucher-page-label)'});
  expect(document.title).toBe(`(voucher-page-doc-title: ${TITLE})`);
  expect(untranslatedCopy([document.getElementById('main')], [TITLE])).toEqual([]);
});

// ── A typed code ──────────────────────────────────────────────────────────────

test('a typed code goes in the request body with the CSRF token; success loads the consultation afresh', async () => {
  serveSession();
  const sent = serveCodePage(signedIn);
  renderAt(`${PAGE}?uselang=en`);
  await typeAndSend('k7q2 m9x4-tbcd');
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}?uselang=en`]));
  // As typed: the server normalises. Not marked as linked, nothing confirmed.
  expect(sent).toEqual([{body: {code: 'k7q2 m9x4-tbcd'}, csrf: 'test-csrf-token', address: `/api/v1/conversations/${SLUG}/access-code`}]);
});

test.each([
  {name: 'a wrong or unusable code', answer: refusal('access_code_invalid', 403, {excludedLetters: false}), shown: '(voucher-invalid)', kept: false},
  {name: 'a miss with I, L, O or U', answer: refusal('access_code_invalid', 403, {excludedLetters: true}), shown: '(voucher-invalid-excluded-letters)', kept: true},
  {name: 'shorter than any code', answer: refusal('access_code_too_short', 400, {minLength: 5}), shown: '(voucher-error-too-short: 5)', kept: true},
  {name: 'nothing entered', answer: refusal('access_code_required', 400), shown: '(voucher-error-empty)', kept: true},
  {name: 'too many attempts', answer: refusal('access_code_throttled', 429, {retryAfterSeconds: 42}), shown: '(voucher-throttled: 42)', kept: true},
  {name: 'already taking part with another code', answer: refusal('access_code_already_joined', 409), shown: '(voucher-already-joined)', kept: false},
  {name: 'the site-wide rate limit', answer: refusal('rate_limited', 429), shown: '(voucher-error-unknown)', kept: true},
  {name: 'an expired session', answer: refusal('csrf_failed', 400), shown: '(voucher-error-unknown)', kept: true},
  {name: 'a server error', answer: refusal('internal_error', 500), shown: '(voucher-error-unknown)', kept: true},
  {name: 'read-only', answer: refusal('read_only', 503), shown: '(read-only-error)', kept: true},
  {name: 'maintenance', answer: refusal('maintenance', 503), shown: '(maintenance-error)', kept: true},
])('typed, refused: $name', async ({answer, shown, kept}) => {
  renderAsQqx();
  serveSession();
  serveCodePage(answer);
  renderAt(PAGE);
  const input = await typeAndSend('TYPED-0000');
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(shown);
  expect(alert).toHaveAttribute('id', 'access-code-error');
  // The error is tied to the field, and the field has the focus again.
  expect(input).toHaveAttribute('aria-invalid', 'true');
  expect(input).toHaveAttribute('aria-describedby', 'access-code-hint access-code-error');
  expect(input).toHaveFocus();
  expect(input.value).toBe(kept ? 'TYPED-0000' : '');
  expect(pageLoads).toEqual([]);
  expect(screen.getByRole('button', {name: '(voucher-page-submit)'})).toBeEnabled();
});

test('a network failure says the code could not be checked and keeps what was typed', async () => {
  renderAsQqx();
  serveSession();
  serveCodePage(() => HttpResponse.error());
  renderAt(PAGE);
  const input = await typeAndSend('TYPED-0000');
  expect(await screen.findByRole('alert')).toHaveTextContent('(voucher-error-unknown)');
  expect(input.value).toBe('TYPED-0000');
});

test('after a refusal the same form sends again', async () => {
  serveSession();
  const sent = serveCodePage(refusal('access_code_invalid', 403, {excludedLetters: false}), signedIn);
  renderAt(PAGE);
  await typeAndSend('ZZ99YY88XX77');
  await screen.findByRole('alert');
  await typeAndSend(CODE);
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}`]));
  expect(sent.map((request) => request.body)).toEqual([{code: 'ZZ99YY88XX77'}, {code: CODE}]);
});

test('an answer that arrives after the visitor left the page moves them nowhere', async () => {
  serveSession();
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  server.use(
    http.get(ENTRY, () => HttpResponse.json({data: {title: TITLE, links: {conversation: `/c/${SLUG}`}}})),
    http.post(ENTRY, async () => {
      await held;
      return signedIn();
    }),
  );
  renderAt(PAGE);
  await typeAndSend(CODE);
  await waitFor(() => expect(atSend.addresses).toHaveLength(1));
  // Leave while the code is being checked.
  fireEvent.click(screen.getByRole('link', {name: testMessages['login-prompt-back']!}));
  await waitFor(() => expect(screen.getByTestId('router-location')).toHaveTextContent('/consultations'));
  const sessionReads = client.getQueryState(['session'])?.dataUpdateCount ?? 0;
  const reread = vi.spyOn(client, 'invalidateQueries');
  release();
  // Awaited events, no clock: the page awaited this answer before the test did, so its own
  // handling has run once the answer settles here.
  await atSend.answers[0]!.catch(() => undefined);
  // The session changed on the server, so the app reads it again; it does not navigate.
  expect(pageLoads).toEqual([]);
  expect(reread).toHaveBeenCalledTimes(1);
  await reread.mock.results[0]!.value;
  expect(client.getQueryState(['session'])?.dataUpdateCount ?? 0).toBeGreaterThan(sessionReads);
  expect(screen.getByTestId('router-location')).toHaveTextContent('/consultations');
});

// ── A linked code: /c/<slug>/v?v=<code> ───────────────────────────────────────

test('a linked code is out of the address before it is sent, and is sent like a typed one', async () => {
  serveSession();
  const sent = serveCodePage(signedIn);
  const entries = globalThis.history.length;
  renderInBrowserAt(`${PAGE}?v=${CODE}&uselang=en#top`);
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}?uselang=en`]));
  // At the moment of the call the address had no code; the other parameters stayed.
  expect(atSend.addresses).toEqual([url(`${PAGE}?uselang=en#top`)]);
  // The current history entry was replaced: Back cannot return to an address with the code.
  expect(globalThis.history.length).toBe(entries);
  // One POST, the code in the body, marked as linked; nothing in the request address.
  expect(sent).toEqual([{body: {code: CODE, linked: true}, csrf: 'test-csrf-token', address: `/api/v1/conversations/${SLUG}/access-code`}]);
  await nowhere(CODE);
});

test('at start-up the code leaves the address before the router exists, and the page sends it once', async () => {
  globalThis.history.replaceState({kept: true}, '', `${PAGE}?uselang=en&v=${CODE}#top`);
  takeLinkedCodeFromAddress();
  expect(globalThis.location.href).toBe(url(`${PAGE}?uselang=en#top`));
  expect(globalThis.history.state).toEqual({kept: true});

  serveSession();
  const sent = serveCodePage(signedIn);
  render(
    <QueryClientProvider client={client = createQueryClient()}>
      <BrowserRouter><App /></BrowserRouter>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}?uselang=en`]));
  expect(sent.map((request) => request.body)).toEqual([{code: CODE, linked: true}]);
  // Taken once: nothing is left to send again.
  expect(consumeLinkedCode(PAGE)).toBeNull();
});

test('start-up touches only the code page, and only a `v`', () => {
  for (const address of ['/c/library-hours/v?uselang=en', '/c/library-hours/v', `/c/library-hours?v=${CODE}`, `/privacy?v=${CODE}`]) {
    globalThis.history.replaceState(null, '', address);
    takeLinkedCodeFromAddress();
    expect(`${globalThis.location.pathname}${globalThis.location.search}`).toBe(address);
  }
  expect(consumeLinkedCode(PAGE)).toBeNull();
  // A code held for one consultation's page is not handed to another's.
  holdLinkedCode('/c/other-room/v', CODE);
  expect(consumeLinkedCode(PAGE)).toBeNull();
  expect(consumeLinkedCode('/c/other-room/v')).toBe(CODE);
});

test('the code is split off the query, whatever else is in it', () => {
  expect(splitLinkedCode(`?v=${CODE}`)).toEqual({code: CODE, search: ''});
  expect(splitLinkedCode(`?uselang=nl&v=${CODE}&v=again`)).toEqual({code: CODE, search: '?uselang=nl'});
  expect(splitLinkedCode('?v=&uselang=nl')).toEqual({code: null, search: '?uselang=nl'});
  expect(splitLinkedCode('?uselang=nl')).toEqual({code: null, search: '?uselang=nl'});
  expect(splitLinkedCode('')).toEqual({code: null, search: ''});
});

test('a linked code inside the app also leaves the router before it is sent', async () => {
  serveSession();
  const sent = serveCodePage(refusal('access_code_invalid', 403, {excludedLetters: false}));
  renderAt(`${PAGE}?v=${CODE}&uselang=en`);
  await screen.findByRole('alert');
  await waitFor(() => expect(screen.getByTestId('router-location')).toHaveTextContent(`${PAGE}?uselang=en`));
  expect(sent.map((request) => request.body)).toEqual([{code: CODE, linked: true}]);
});

test.each([
  {name: 'not valid', answer: refusal('access_code_invalid', 403, {excludedLetters: false}), shown: '(voucher-invalid)'},
  {name: 'the link no longer logs in', answer: refusal('access_code_link_ended', 403), shown: '(voucher-link-resume-ended)'},
  {name: 'too many attempts', answer: refusal('access_code_throttled', 429, {retryAfterSeconds: 30}), shown: '(voucher-throttled: 30)'},
  {name: 'already taking part with another code', answer: refusal('access_code_already_joined', 409), shown: '(voucher-already-joined)'},
  {name: 'could not be checked', answer: refusal('internal_error', 500), shown: '(voucher-error-unknown)'},
])('linked, refused: $name: the form, and the code nowhere', async ({answer, shown}) => {
  renderAsQqx();
  serveSession();
  serveCodePage(answer);
  renderAt(`${PAGE}?v=${CODE}`);
  expect(await screen.findByRole('alert')).toHaveTextContent(shown);
  expect((await screen.findByRole<HTMLInputElement>('textbox', {name: '(voucher-page-label)'})).value).toBe('');
  await nowhere(CODE);
  expect(pageLoads).toEqual([]);
});

test('a linked code that cannot be right as written goes in the field to correct, and nowhere else', async () => {
  serveSession();
  serveCodePage(refusal('access_code_invalid', 403, {excludedLetters: true}));
  renderAt(`${PAGE}?v=OO1L-ABCD-EFGH`);
  await screen.findByRole('alert');
  expect((await field()).value).toBe('OO1L-ABCD-EFGH');
  expect(placesHolding('OO1L-ABCD-EFGH', {exceptField: true}).filter((place) => place !== 'page markup')).toEqual([]);
});

test('while a linked code is checked the form is not shown, and the code is sent once', async () => {
  serveSession();
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const sent: unknown[] = [];
  server.use(
    http.get(ENTRY, () => HttpResponse.json({data: {title: TITLE, links: {conversation: `/c/${SLUG}`}}})),
    http.post(ENTRY, async ({request}) => {
      sent.push(await request.json());
      await held;
      return signedIn();
    }),
  );
  renderAt(`${PAGE}?v=${CODE}`);
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(document.querySelector('#main [role="status"]')).toHaveTextContent(testMessages['common-loading']!);
  expect(screen.queryByRole('textbox')).toBeNull();
  release();
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}`]));
  expect(sent).toHaveLength(1);
});

// ── The code is kept nowhere ──────────────────────────────────────────────────

test('a typed code is in no cache key, storage, link or address, during and after', async () => {
  serveSession();
  serveCodePage(refusal('access_code_throttled', 429, {retryAfterSeconds: 30}));
  renderAt(PAGE);
  await typeAndSend(CODE);
  await screen.findByRole('alert');
  // It stays in the field the visitor typed it in, to send again; that is the only place.
  expect(placesHolding(CODE, {exceptField: true}).filter((place) => place !== 'page markup')).toEqual([]);
  expect(client.getMutationCache().getAll()).toEqual([]);
  expect(client.getQueryCache().getAll().map((query) => query.queryKey)).toContainEqual(['access-code-page', SLUG]);
});

test('the language switcher never carries a code', async () => {
  // Any page, with a code left in the address by a mistyped link.
  expect(localeHref({pathname: '/privacy', search: `?v=${CODE}&x=1`, hash: '#top'}, 'nl')).toBe('/privacy?x=1&uselang=nl#top');
  serveSession('anonymous', [{code: 'en', name: 'English'}, {code: 'nl', name: 'Nederlands'}]);
  renderAt(`/privacy?v=${CODE}&x=1`);
  const switcher = await screen.findByRole('combobox', {name: testMessages['base-language-label']!});
  const carried = [...switcher.closest('form')!.querySelectorAll<HTMLInputElement>('input[type="hidden"]')].map((input) => [input.name, input.value]);
  expect(carried).toEqual([['x', '1']]);
});

// ── Already logged in with another account: the switch question ───────────────

const wikimediaSwitch = {
  current: 'wikimedia', currentConsultation: null,
  consultation: {title: TITLE, excerpt: 'Help decide when the library opens.'},
};
const codeAccountSwitch = {
  current: 'access-code', currentConsultation: {title: 'Other <i>room</i>', href: '/c/other-room'},
  consultation: {title: 'Library <b>hours</b>', excerpt: ''},
};

test('a Wikimedia account is asked before the code replaces it; confirming sends the code again', async () => {
  serveSession('authenticated');
  const sent = serveCodePage(refusal('access_code_switch_required', 409, wikimediaSwitch), signedIn);
  renderAt(`${PAGE}?v=${CODE}&uselang=en`);
  const heading = await screen.findByRole('heading', {level: 1, name: testMessages['voucher-switch-heading']!});
  expect(heading).toHaveFocus();
  // Which consultation this is: its title and the start of its introduction.
  expect(screen.getByText(TITLE, {selector: 'p'})).toBeVisible();
  expect(screen.getByText('Help decide when the library opens.')).toBeVisible();
  expect(screen.getByText(testMessages['voucher-switch-body']!)).toBeVisible();
  // Cancel keeps the account and leaves for the list, not the page that would ask again.
  expect(screen.getByRole('link', {name: testMessages['voucher-switch-cancel']!})).toHaveAttribute('href', '/consultations?uselang=en');
  // Nothing happened yet, and the code is held in memory only.
  expect(pageLoads).toEqual([]);
  expect(sent.map((request) => request.body)).toEqual([{code: CODE, linked: true}]);
  await nowhere(CODE);

  fireEvent.click(screen.getByRole('button', {name: testMessages['voucher-switch-confirm']!}));
  await waitFor(() => expect(pageLoads).toEqual([`/c/${SLUG}?uselang=en`]));
  expect(sent[1]!.body).toEqual({code: CODE, linked: true, confirm: true});
  expect(sent).toHaveLength(2);
});

test('a typed code gets the same question, and Cancel sends nothing', async () => {
  serveSession('authenticated');
  const sent = serveCodePage(refusal('access_code_switch_required', 409, wikimediaSwitch), signedIn);
  renderAt(PAGE);
  await typeAndSend(CODE);
  await screen.findByRole('heading', {level: 1, name: testMessages['voucher-switch-heading']!});
  expect(screen.queryByRole('textbox')).toBeNull();
  await nowhere(CODE);
  fireEvent.click(screen.getByRole('link', {name: testMessages['voucher-switch-cancel']!}));
  await waitFor(() => expect(screen.getByTestId('router-location')).toHaveTextContent('/consultations'));
  expect(sent).toHaveLength(1);
  expect(pageLoads).toEqual([]);
});

test('another single-consultation account is named by its consultation, titles as text', async () => {
  serveSession('voucher');
  serveCodePage(refusal('access_code_switch_required', 409, codeAccountSwitch));
  renderAt(`${PAGE}?v=${CODE}`);
  await screen.findByRole('heading', {level: 1, name: testMessages['voucher-switch-heading']!});
  const main = document.getElementById('main')!;
  // Both titles are shown as written: markup in a title is text, never an element.
  expect(main).toHaveTextContent('Other <i>room</i>');
  expect(main).toHaveTextContent('Library <b>hours</b>');
  expect(main.querySelector('i, b')).toBeNull();
  // The message's own emphasis stays.
  expect(main.querySelectorAll('strong')).toHaveLength(2);
  // Cancel keeps the account: back to the consultation it belongs to.
  expect(screen.getByRole('link', {name: testMessages['voucher-switch-voucher-cancel']!})).toHaveAttribute('href', '/c/other-room');
  expect(screen.queryByText(testMessages['voucher-switch-body']!)).toBeNull();
  expect(screen.queryByRole('link', {name: testMessages['voucher-switch-cancel']!})).toBeNull();
});

test('a refusal after confirming goes back to the form', async () => {
  renderAsQqx();
  serveSession('authenticated');
  serveCodePage(refusal('access_code_switch_required', 409, wikimediaSwitch), refusal('access_code_throttled', 429, {retryAfterSeconds: 12}));
  renderAt(`${PAGE}?v=${CODE}`);
  fireEvent.click(await screen.findByRole('button', {name: '(voucher-switch-confirm)'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('(voucher-throttled: 12)');
  await nowhere(CODE);
});

test('under qqx, the switch question carries no English', async () => {
  renderAsQqx();
  serveSession('voucher');
  serveCodePage(refusal('access_code_switch_required', 409, codeAccountSwitch));
  renderAt(`${PAGE}?v=${CODE}`);
  await screen.findByRole('heading', {level: 1, name: '(voucher-switch-heading)'});
  expect(untranslatedCopy([document.getElementById('main')], ['Other <i>room</i>', 'Library <b>hours</b>'])).toEqual([]);
});

// ── No such consultation, or one that takes no codes ──────────────────────────

const notFound = () => HttpResponse.json({error: {code: 'not_found', message: 'Not found.'}}, {status: 404});

test('a consultation that takes no codes shows "not found", no form', async () => {
  serveSession();
  server.use(http.get(ENTRY, notFound), http.post(ENTRY, notFound));
  renderAt(`${PAGE}?v=${CODE}`);
  expect(await screen.findByRole('heading', {level: 1, name: testMessages['errorpage-404-title']!})).toBeVisible();
  expect(screen.queryByRole('textbox')).toBeNull();
  await nowhere(CODE);
});

test('a page read that fails for another reason says the consultation is unavailable', async () => {
  serveSession();
  server.use(http.get(ENTRY, refusal('internal_error', 500)));
  renderAt(PAGE);
  expect(await screen.findByRole('heading', {level: 1, name: testMessages['conv-unavailable-heading']!}, {timeout: 20_000})).toBeVisible();
  expect(screen.queryByRole('textbox')).toBeNull();
});
