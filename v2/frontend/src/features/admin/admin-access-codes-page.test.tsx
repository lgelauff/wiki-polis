import {Suspense} from 'react';
import {QueryClientProvider, type QueryClient} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminAccessCodesPage} from './admin-access-codes-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

/** Settings › Access codes (#544). The page is read under the qqx locale, where every
 *  message shows as its key: the tests check what is on the page and what is sent, not
 *  how it is worded. What the server answers is tested in
 *  tests/test_admin_access_codes_api.py. */

type Settings = components['schemas']['AdminSettings'];
type Batches = components['schemas']['AdminAccessCodeBatches'];
type Batch = components['schemas']['AdminAccessCodeBatch'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const SETTINGS_URL = url('/api/v1/admin/conversations/7/settings');
const BATCHES_URL = url('/api/v1/admin/conversations/7/access-code-batches');
const IMPORTS_URL = url('/api/v1/admin/conversations/7/access-code-imports');
const TITLE = 'Community strategy';
// Synthetic codes.
const CODE = 'K7Q2M9X4TBCD';
const OTHER = 'M3N8P5R6SVWX';

const settings: Settings = {
  conversation: {
    id: 7, slug: 'community-strategy', title: TITLE,
    introHtml: '', outroHtml: '', introMarkdown: '', outroMarkdown: '', accessPolicy: 'invite_only',
    gated: true, gatingType: 'voucher', announce: false, information: false,
    resultsShared: false, showUsernames: false, accessRequestText: null,
    phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation', reminderChannels: 'email', newStatementsClosed: false,
    polisId: 'polis-community-strategy',
  },
  recommendations: {tier: 'medium', tiers: [
    {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8}},
  ]},
  eligibility: {configured: false, eventId: '', label: null, policy: null},
  capabilities: {edit: true, switchDemo: false},
  accessChange: {roundStarted: false, peopleAffected: false},
  links: {self: SETTINGS_URL, lifecycle: '/admin/conversations/7'},
};

const batch = (id: number, label: string | null, unused = 3, redeemed = 0, withdrawn = 0): Batch => (
  {id, label, createdAt: '2026-08-01T10:00:00Z', counts: {unused, redeemed, withdrawn}}
);

function batchesPayload(batches: Batch[], manage = true): Batches {
  return {
    conversation: {id: 7, slug: 'community-strategy', title: TITLE},
    batches,
    capabilities: {manage},
    limits: {codesPerRequest: 20000, codeMinLength: 5, codeMaxLength: 64, weakCodeLength: 8},
    links: {self: BATCHES_URL, conversation: '/admin/conversations/7', entry: '/c/community-strategy/v'},
  };
}

function serve(batches: Batch[], {manage = true, gatingType = 'voucher' as Settings['conversation']['gatingType']} = {}) {
  server.use(
    http.get(SETTINGS_URL, () => HttpResponse.json({data: {
      ...settings, conversation: {...settings.conversation, gatingType},
      capabilities: {edit: manage, switchDemo: false},
    }})),
    http.get(BATCHES_URL, () => HttpResponse.json({data: batchesPayload(batches, manage)})),
  );
}

function renderPage(client: QueryClient = createQueryClient()) {
  renderAsQqx();
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/admin/conversations/7/settings/vouchers']}>
        <Suspense fallback={null}>
          <MessageProvider><AdminAccessCodesPage conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const main = () => screen.getByRole('main');
const form = (headingKey: string) => screen.getByRole('heading', {name: `(${headingKey})`}).closest('section')!;
const field = (scope: HTMLElement, labelKey: string) => within(scope).getByLabelText(`(${labelKey})`);

/** Everywhere a page could leave a code behind: both React Query caches (the mutation
 *  cache keeps variables and results), the browser's two stores, and the address. */
function placesHolding(client: QueryClient, code: string): string[] {
  const needle = code.toLowerCase();
  const held = (value: unknown) => (JSON.stringify(value) ?? '').toLowerCase().includes(needle);
  const found: string[] = [];
  for (const query of client.getQueryCache().getAll()) {
    if (held([query.queryKey, query.state.data])) found.push(`query ${JSON.stringify(query.queryKey)}`);
  }
  for (const mutation of client.getMutationCache().getAll()) {
    if (held([mutation.state.variables, mutation.state.data, mutation.options.mutationKey])) found.push('mutation');
  }
  for (const [name, store] of [['localStorage', globalThis.localStorage], ['sessionStorage', globalThis.sessionStorage]] as const) {
    for (let index = 0; index < store.length; index += 1) {
      const key = store.key(index)!;
      if (held([key, store.getItem(key)])) found.push(name);
    }
  }
  if (held(globalThis.location.href)) found.push('address');
  return found;
}

/** Words on the page that no message supplied. Dates are left out: they are formatted,
 *  not translated. `content` is what the fixture supplied. */
function unkeyedWords(root: Element | null, content: string[] = []): string[] {
  const copy = root!.cloneNode(true) as Element;
  for (const time of copy.querySelectorAll('time')) time.remove();
  return untranslatedCopy([copy], content);
}
const rows = () => within(main()).getAllByRole('listitem')
  .filter((item) => item.classList.contains('admin-row'));

test('each batch is one row with its label and its three counts, as text', async () => {
  serve([batch(61, 'Workshop', 8, 3, 1), batch(62, null, 2, 0, 0)]);
  renderPage();

  await waitFor(() => expect(rows()).toHaveLength(2), {timeout: 10_000});
  expect(rows()[0]).toHaveTextContent('(admin-codes-counts: 8, 3, 1)');
  expect(rows()[1]).toHaveTextContent('(admin-codes-batch-unlabelled)');
  expect(rows()[1]).toHaveTextContent('(admin-codes-counts: 2, 0, 0)');
  // Information is never an action: a count is neither a link nor a button.
  for (const row of rows()) expect(row.querySelector('a')).toBeNull();
  expect(within(main()).queryByText(/^Also coming:/)).toBeNull();
  expect(unkeyedWords(main().querySelector('.settings-page section'), ['Workshop'])).toEqual([]);
});

test('no batches: one line says so', async () => {
  serve([]);
  renderPage();

  expect(await screen.findByText('(admin-codes-empty)', {}, {timeout: 10_000})).toBeVisible();
  expect(within(main()).queryAllByRole('listitem').filter((item) => item.classList.contains('admin-row'))).toEqual([]);
});

test('when access is not by code, one line says the codes are not in effect and the list is muted', async () => {
  serve([batch(61, 'Workshop')], {gatingType: 'invite_only'});
  renderPage();

  const note = await screen.findByText(/^\(admin-codes-unavailable: /, {}, {timeout: 10_000});
  expect(note).toHaveTextContent('(admin-access-admission-invited)');
  expect(note.closest('.admin-muted')).not.toBeNull();
  expect(rows()[0]?.closest('.admin-muted')).not.toBeNull();
});

// ── Generate ──────────────────────────────────────────────────────────────────

type BatchBody = components['schemas']['AdminAccessCodeBatchRequest'];

/** Answers each generate request with the next list of codes. */
function serveGenerate(lists: string[][], hold?: Promise<void>) {
  const sent: Array<{body: BatchBody; csrf: string | null}> = [];
  server.use(http.post(BATCHES_URL, async ({request}) => {
    const body = await request.json() as BatchBody;
    sent.push({body, csrf: request.headers.get('X-CSRFToken')});
    await hold;
    const codes = lists[sent.length - 1]!;
    return HttpResponse.json({data: {
      batchId: 70 + sent.length, codes,
      batches: [batch(70 + sent.length, body.label, codes.length)],
    }}, {status: 201});
  }));
  return sent;
}

async function generate(count: string, label?: string) {
  await screen.findByRole('heading', {name: '(admin-codes-generate-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-generate-heading');
  if (label !== undefined) fireEvent.change(field(section, 'admin-codes-label'), {target: {value: label}});
  fireEvent.change(field(section, 'admin-codes-generate-count'), {target: {value: count}});
  const button = within(section).getByRole('button', {name: '(admin-codes-generate-submit)'});
  fireEvent.click(button);
  return {section, button};
}

const sheet = (label: string) => screen.getByRole('heading', {name: `(admin-codes-new-heading: ${label})`}).closest('section')!;
const LINK = (code: string) => `${globalThis.location.origin}/c/community-strategy/v?v=${code}`;

test('generate sends the label and the number once, and shows the new codes with their links', async () => {
  serve([]);
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const sent = serveGenerate([[CODE, OTHER]], held);
  const client = createQueryClient();
  renderPage(client);

  const {section, button} = await generate('2', ' Workshop ');
  await waitFor(() => expect(button).toBeDisabled());
  fireEvent.submit(section.querySelector('form')!);
  release();

  const made = await screen.findByRole('heading', {name: '(admin-codes-new-heading: Workshop)'});
  expect(sent).toEqual([{body: {label: 'Workshop', count: 2}, csrf: 'test-csrf-token'}]);
  const items = within(sheet('Workshop')).getAllByRole('listitem');
  expect(items.map((item) => item.textContent)).toEqual([
    `K7Q2 M9X4 TBCD${LINK(CODE)}`, `M3N8 P5R6 SVWX${LINK(OTHER)}`,
  ]);
  // Said once, also to a screen reader; the list is text, not links to follow.
  expect(within(sheet('Workshop')).getByRole('status')).toHaveTextContent('(admin-codes-new-once: 2)');
  expect(sheet('Workshop').querySelector('a')).toBeNull();
  expect(rows()[0]).toHaveTextContent('(admin-codes-counts: 2, 0, 0)');
  expect(field(section, 'admin-codes-generate-count')).toHaveValue(null);
  expect(made).toBeVisible();
  expect(unkeyedWords(sheet('Workshop'), ['Workshop', TITLE, 'K7Q2 M9X4 TBCD', 'M3N8 P5R6 SVWX', LINK(CODE), LINK(OTHER)])).toEqual([]);
});

test('the new codes live in the page component only: no cache, no storage, no address', async () => {
  serve([]);
  serveGenerate([[CODE, OTHER]]);
  const client = createQueryClient();
  const page = renderPage(client);

  await generate('2', 'Workshop');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: Workshop)'});
  expect(main()).toHaveTextContent('K7Q2 M9X4 TBCD');
  for (const code of [CODE, OTHER]) expect(placesHolding(client, code)).toEqual([]);

  // Leaving the page drops them: the same query client, the page opened again.
  page.unmount();
  renderPage(client);
  await screen.findByRole('heading', {name: '(admin-codes-generate-heading)'}, {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: /admin-codes-new-heading/})).toBeNull();
  expect(document.body).not.toHaveTextContent('K7Q2');
  for (const code of [CODE, OTHER]) expect(placesHolding(client, code)).toEqual([]);
});

test('placesHolding finds a code in each place it looks', async () => {
  const client = createQueryClient();
  client.setQueryData(['probe'], {codes: [CODE]});
  await client.getMutationCache().build(client, {mutationFn: async (code: string) => code}).execute(CODE);
  globalThis.localStorage.setItem('probe', CODE);
  globalThis.sessionStorage.setItem('probe', CODE.toLowerCase());
  globalThis.history.replaceState(null, '', `/?v=${CODE}`);

  expect(placesHolding(client, CODE)).toEqual(
    ['query ["probe"]', 'mutation', 'localStorage', 'sessionStorage', 'address']);
});

test('download builds the CSV from the codes on the page, without a request', async () => {
  serve([]);
  serveGenerate([[CODE, OTHER]]);
  const blobs: Blob[] = [];
  const names: string[] = [];
  const createObjectURL = vi.fn((blob: Blob) => { blobs.push(blob); return 'blob:codes'; });
  Object.assign(URL, {createObjectURL, revokeObjectURL: vi.fn()});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
    names.push(`${this.download} <- ${this.getAttribute('href')}`);
  });
  renderPage();
  await generate('2', 'Workshop');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: Workshop)'});
  const requests: string[] = [];
  server.events.on('request:start', ({request}) => { requests.push(request.url); });

  fireEvent.click(within(sheet('Workshop')).getByRole('button', {name: '(admin-codes-new-download)'}));

  expect(names).toEqual(['access-codes-community-strategy.csv <- blob:codes']);
  expect(await blobs[0]!.text()).toBe(
    `code,url\r\n${CODE},${LINK(CODE)}\r\n${OTHER},${LINK(OTHER)}\r\n`);
  expect(requests).toEqual([]);
  await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:codes'), {timeout: 5000});
  server.events.removeAllListeners();
});

test('closing the tab asks first while a new list is neither downloaded nor printed', async () => {
  serve([]);
  serveGenerate([[CODE], [OTHER]]);
  Object.assign(URL, {createObjectURL: vi.fn(() => 'blob:codes'), revokeObjectURL: vi.fn()});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  vi.stubGlobal('print', () => {});
  const leave = () => {
    const event = new Event('beforeunload', {cancelable: true});
    globalThis.dispatchEvent(event);
    return event.defaultPrevented;
  };
  renderPage();
  await screen.findByRole('heading', {name: '(admin-codes-generate-heading)'}, {timeout: 10_000});
  expect(leave()).toBe(false);

  await generate('1', 'First');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: First)'});
  expect(leave()).toBe(true);
  fireEvent.click(within(sheet('First')).getByRole('button', {name: '(admin-codes-new-download)'}));
  await waitFor(() => expect(leave()).toBe(false));

  // A second list asks again until it is printed.
  await generate('1', 'Second');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: Second)'});
  expect(leave()).toBe(true);
  fireEvent.click(within(sheet('Second')).getByRole('button', {name: '(admin-codes-new-print)'}));
  await waitFor(() => expect(leave()).toBe(false));
  vi.unstubAllGlobals();
});

test('print marks the one list for the print stylesheet until printing is over', async () => {
  serve([]);
  serveGenerate([[CODE], [OTHER]]);
  renderPage();
  await generate('1', 'First');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: First)'});
  await generate('1', 'Second');
  await screen.findByRole('heading', {name: '(admin-codes-new-heading: Second)'});
  // A second batch does not replace the first list: neither was saved yet.
  expect(sheet('First')).toHaveTextContent('K7Q2 M9X4 TBCD');
  const marked: string[][] = [];
  vi.stubGlobal('print', () => {
    marked.push([...document.querySelectorAll('.admin-codes__sheet--printing h2')].map((h) => h.textContent ?? ''));
  });

  fireEvent.click(within(sheet('First')).getByRole('button', {name: '(admin-codes-new-print)'}));

  expect(marked).toEqual([['(admin-codes-new-heading: First)']]);
  // print() may return before the print is made: the mark stays until the browser says
  // printing is over.
  await new Promise((resolve) => { setTimeout(resolve, 20); });
  expect(document.querySelectorAll('.admin-codes__sheet--printing')).toHaveLength(1);
  fireEvent(globalThis as unknown as Window, new Event('afterprint'));
  await waitFor(() => expect(document.querySelector('.admin-codes__sheet--printing')).toBeNull());
  vi.unstubAllGlobals();
});

test('a small number brings a plain warning; the form can still be sent', async () => {
  serve([]);
  const sent = serveGenerate([[CODE, OTHER, 'A1B2C3D4E5F6']]);
  renderPage();
  await screen.findByRole('heading', {name: '(admin-codes-generate-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-generate-heading');
  const count = field(section, 'admin-codes-generate-count');

  fireEvent.change(count, {target: {value: '5'}});
  expect(within(section).getByRole('status')).toBeEmptyDOMElement();
  fireEvent.change(count, {target: {value: '3'}});
  expect(within(section).getByRole('status')).toHaveTextContent('(admin-codes-generate-small: 5)');
  expect(count).toHaveAccessibleDescription('(admin-codes-generate-small: 5)');
  fireEvent.click(within(section).getByRole('button', {name: '(admin-codes-generate-submit)'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]!.body.count).toBe(3);
});

test('a number outside 1 to the cap is not sent', async () => {
  serve([]);
  const sent = serveGenerate([[CODE]]);
  renderPage();
  for (const value of ['0', '20001', '']) {
    const {section} = await generate(value);
    fireEvent.submit(section.querySelector('form')!);
  }
  await generate('1');
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]!.body.count).toBe(1);
});

test('a failed generate is said as an error and shows no list', async () => {
  serve([]);
  server.use(http.post(BATCHES_URL, () => HttpResponse.json(
    {error: {code: 'rate_limited', message: 'Too many.'}}, {status: 429})));
  renderPage();

  const {section} = await generate('2');

  expect(await within(section).findByRole('alert')).toHaveTextContent('(adminconv-command-failed)');
  expect(screen.queryByRole('heading', {name: /admin-codes-new-heading/})).toBeNull();
  expect(field(section, 'admin-codes-generate-count')).toHaveValue(2);
});

// ── Import ────────────────────────────────────────────────────────────────────

type ImportBody = components['schemas']['AdminAccessCodeImportRequest'];
type ImportOutcome = components['schemas']['AdminAccessCodeImportReceipt']['outcome'];

function serveImport(outcome: ImportOutcome, batches: Batch[], hold?: Promise<void>) {
  const sent: Array<{body: ImportBody; csrf: string | null}> = [];
  server.use(http.post(IMPORTS_URL, async ({request}) => {
    sent.push({body: await request.json() as ImportBody, csrf: request.headers.get('X-CSRFToken')});
    await hold;
    return HttpResponse.json({data: {batchId: outcome.added ? 63 : null, outcome, batches}});
  }));
  return sent;
}

test('import sends the label and the lines once, and shows counts, never the codes', async () => {
  serve([]);
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const sent = serveImport(
    {added: 2, duplicates: 1, weak: 1, rejected: ['AB1']}, [batch(63, 'Letters', 2)], held);
  const client = createQueryClient();
  renderPage(client);

  await screen.findByRole('heading', {name: '(admin-codes-import-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-import-heading');
  // Prefilled with a default the organizer can change.
  expect(field(section, 'admin-codes-label')).toHaveValue(
    `(admin-codes-label-default: ${new Date().toISOString().slice(0, 10)})`);
  fireEvent.change(field(section, 'admin-codes-label'), {target: {value: ' Letters '}});
  fireEvent.change(field(section, 'admin-codes-import-codes'), {target: {value: `${CODE}\n\n${OTHER}\nAB1\n`}});
  const button = within(section).getByRole('button', {name: '(admin-codes-import-submit)'});
  fireEvent.click(button);
  await waitFor(() => expect(button).toBeDisabled());
  fireEvent.submit(section.querySelector('form')!);
  release();

  const status = within(section).getByRole('status');
  await waitFor(() => expect(status).toHaveTextContent('(admin-codes-imported: 2)'));
  expect(sent).toEqual([{body: {label: 'Letters', codes: [CODE, OTHER, 'AB1']}, csrf: 'test-csrf-token'}]);
  expect(status).toHaveTextContent('(admin-codes-import-duplicates: 1)');
  expect(status).toHaveTextContent('(admin-codes-import-weak: 1, 8)');
  expect(status).toHaveTextContent('(admin-codes-import-rejected: 1, 5, 64)');
  expect(within(status).getByRole('listitem')).toHaveTextContent('AB1');
  // The saved list leaves the page, the new batch is in the list, and the codes are
  // nowhere a later page could find them.
  expect(field(section, 'admin-codes-import-codes')).toHaveValue('');
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent('Letters');
  expect(main()).not.toHaveTextContent(CODE);
  expect(placesHolding(client, CODE)).toEqual([]);
  expect(placesHolding(client, OTHER)).toEqual([]);
  expect(unkeyedWords(section, ['Letters', 'AB1'])).toEqual([]);
});

test('an import that saved nothing says so and keeps the list for correcting', async () => {
  serve([]);
  serveImport({added: 0, duplicates: 0, weak: 0, rejected: ['AB1']}, []);
  renderPage();

  await screen.findByRole('heading', {name: '(admin-codes-import-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-import-heading');
  fireEvent.change(field(section, 'admin-codes-import-codes'), {target: {value: 'ab1'}});
  fireEvent.click(within(section).getByRole('button', {name: '(admin-codes-import-submit)'}));

  await waitFor(() => expect(within(section).getByRole('status')).toHaveTextContent('(admin-codes-import-none)'));
  expect(field(section, 'admin-codes-import-codes')).toHaveValue('ab1');
});

test('a failed import is said as an error and keeps the list', async () => {
  serve([]);
  server.use(http.post(IMPORTS_URL, () => HttpResponse.json(
    {error: {code: 'save_failed', message: 'Not saved.'}}, {status: 503})));
  const client = createQueryClient();
  renderPage(client);

  await screen.findByRole('heading', {name: '(admin-codes-import-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-import-heading');
  fireEvent.change(field(section, 'admin-codes-import-codes'), {target: {value: CODE}});
  fireEvent.click(within(section).getByRole('button', {name: '(admin-codes-import-submit)'}));

  expect(await within(section).findByRole('alert')).toHaveTextContent('(adminconv-command-failed)');
  expect(field(section, 'admin-codes-import-codes')).toHaveValue(CODE);
  expect(placesHolding(client, CODE)).toEqual([]);
});

test('a chosen file is read into the list in the browser; nothing is sent yet', async () => {
  serve([]);
  const sent = serveImport({added: 1, duplicates: 0, weak: 0, rejected: []}, []);
  renderPage();

  await screen.findByRole('heading', {name: '(admin-codes-import-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-import-heading');
  const file = new File([`code,url\n${CODE},https://proto.example/c/x/v?v=${CODE}\n`], 'codes.csv', {type: 'text/csv'});
  fireEvent.change(field(section, 'admin-codes-import-file'), {target: {files: [file]}});

  await waitFor(() => expect(field(section, 'admin-codes-import-codes')).toHaveValue(
    `code,url\n${CODE},https://proto.example/c/x/v?v=${CODE}\n`));
  expect(sent).toEqual([]);
});

test('a moderator gets the counts and nothing to press or type', async () => {
  serve([batch(61, 'Workshop')], {manage: false});
  renderPage();

  await waitFor(() => expect(rows()).toHaveLength(1), {timeout: 10_000});
  for (const key of ['import', 'generate', 'withdraw-code']) {
    expect(screen.queryByRole('heading', {name: `(admin-codes-${key}-heading)`})).toBeNull();
  }
  expect(within(main()).queryAllByRole('textbox')).toEqual([]);
  expect(within(main()).queryAllByRole('button')).toEqual([]);
});

test('while access is not by code an organizer can withdraw codes, not add them', async () => {
  serve([batch(61, 'Workshop')], {gatingType: 'invite_only'});
  renderPage();

  await waitFor(() => expect(rows()).toHaveLength(1), {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: '(admin-codes-import-heading)'})).toBeNull();
  expect(screen.queryByRole('heading', {name: '(admin-codes-generate-heading)'})).toBeNull();
  expect(within(main()).getAllByRole('button').map((button) => button.textContent)).toEqual([
    '(admin-codes-withdraw-batch) — Workshop', '(admin-codes-withdraw-code-submit)',
  ]);
});

// ── Withdraw ──────────────────────────────────────────────────────────────────

const WITHDRAWALS_URL = url('/api/v1/admin/conversations/7/access-code-withdrawals');
const batchWithdrawalUrl = (id: number) => `${BATCHES_URL}/${id}/withdrawal`;
const polite = () => document.querySelector('[aria-live="polite"]');
const withdrawButton = (row: HTMLElement) => within(row).queryByRole('button', {name: /^\(admin-codes-withdraw-batch\)/});

test('withdrawing a batch asks first, sends once, shows the new counts and says so', async () => {
  serve([batch(61, 'Workshop', 8, 3, 0), batch(62, 'All used', 0, 4, 0)]);
  const sent: Array<string | null> = [];
  server.use(http.post(batchWithdrawalUrl(61), ({request}) => {
    sent.push(request.headers.get('X-CSRFToken'));
    return HttpResponse.json({data: {batchId: 61, withdrawn: 8,
      batches: [batch(61, 'Workshop', 0, 3, 8), batch(62, 'All used', 0, 4, 0)]}});
  }));
  const asked: string[] = [];
  let answer = false;
  vi.stubGlobal('confirm', (question: string) => { asked.push(question); return answer; });
  renderPage();
  await waitFor(() => expect(rows()).toHaveLength(2), {timeout: 10_000});

  // Nothing unused, nothing to withdraw: no button. The action is red and names its batch.
  expect(withdrawButton(rows()[1]!)).toBeNull();
  const button = withdrawButton(rows()[0]!)!;
  expect(button).toHaveClass('admin-row__text-button--danger');
  expect(button).toHaveAccessibleName('(admin-codes-withdraw-batch) — Workshop');

  fireEvent.click(button);
  expect(asked).toEqual(['(admin-codes-withdraw-batch-confirm: Workshop, 8)']);
  expect(sent).toEqual([]);
  answer = true;
  fireEvent.click(button);
  fireEvent.click(button);

  await waitFor(() => expect(rows()[0]).toHaveTextContent('(admin-codes-counts: 0, 3, 8)'));
  expect(sent).toEqual(['test-csrf-token']);
  expect(polite()).toHaveTextContent('(admin-codes-withdraw-batch-done: 8)');
  expect(withdrawButton(rows()[0]!)).toBeNull();
  await waitFor(() => expect(rows()[0]!.querySelector('.admin-row__text')).toHaveFocus());
  vi.unstubAllGlobals();
});

test('a failed batch withdrawal is said as an error and the row keeps its button', async () => {
  serve([batch(61, 'Workshop', 8, 3, 0)]);
  server.use(http.post(batchWithdrawalUrl(61), () => HttpResponse.json(
    {error: {code: 'not_found', message: 'No such batch.'}}, {status: 404})));
  vi.stubGlobal('confirm', () => true);
  renderPage();
  await waitFor(() => expect(rows()).toHaveLength(1), {timeout: 10_000});

  fireEvent.click(withdrawButton(rows()[0]!)!);

  // The console's own always-mounted region reads the toast out.
  await waitFor(() => expect(document.querySelector('[aria-live="assertive"]')).toHaveTextContent('(adminconv-command-failed)'));
  expect(document.querySelector('.toast--error')).toHaveTextContent('(adminconv-command-failed)');
  expect(withdrawButton(rows()[0]!)).toBeEnabled();
  vi.unstubAllGlobals();
});

function serveWithdrawal(accountLoggedOut: boolean) {
  const sent: Array<{body: unknown; csrf: string | null}> = [];
  server.use(http.post(WITHDRAWALS_URL, async ({request}) => {
    sent.push({body: await request.json(), csrf: request.headers.get('X-CSRFToken')});
    return HttpResponse.json({data: {withdrawn: true, accountLoggedOut}});
  }));
  return sent;
}

async function typeCode(code: string) {
  await screen.findByRole('heading', {name: '(admin-codes-withdraw-code-heading)'}, {timeout: 10_000});
  const section = form('admin-codes-withdraw-code-heading');
  const input = field(section, 'voucher-page-label');
  fireEvent.change(input, {target: {value: code}});
  fireEvent.click(within(section).getByRole('button', {name: '(admin-codes-withdraw-code-submit)'}));
  return {section, input};
}

test('withdrawing a typed code asks first, sends it once, and keeps it nowhere', async () => {
  serve([batch(61, 'Workshop', 8, 3, 0)]);
  const sent = serveWithdrawal(false);
  let counts = 0;
  server.events.on('request:start', ({request}) => {
    if (request.method === 'GET' && request.url === BATCHES_URL) counts += 1;
  });
  const asked: string[] = [];
  let answer = false;
  vi.stubGlobal('confirm', (question: string) => { asked.push(question); return answer; });
  const client = createQueryClient();
  renderPage(client);

  const {section, input} = await typeCode(CODE);
  expect(asked).toEqual(['(admin-codes-withdraw-code-confirm)']);
  expect(sent).toEqual([]);
  expect(input).toHaveValue(CODE);
  answer = true;
  const before = counts;
  fireEvent.click(within(section).getByRole('button', {name: '(admin-codes-withdraw-code-submit)'}));

  expect(await within(section).findByText('(admin-codes-withdraw-code-done)')).toBeVisible();
  expect(within(section).getByRole('status')).toHaveTextContent('(admin-codes-withdraw-code-done)');
  expect(sent).toEqual([{body: {code: CODE}, csrf: 'test-csrf-token'}]);
  // The code is gone from the field, and was never in a cache, a store or the address.
  expect(input).toHaveValue('');
  expect(document.body).not.toHaveTextContent(CODE);
  expect(placesHolding(client, CODE)).toEqual([]);
  // The counts are read again: the code may have been one of a batch.
  await waitFor(() => expect(counts).toBeGreaterThan(before));
  expect(input).toHaveAccessibleDescription('(voucher-page-hint)');
  expect(unkeyedWords(section)).toEqual([]);
  server.events.removeAllListeners();
  vi.unstubAllGlobals();
});

test('a typed code that was in use adds only that its account is logged out', async () => {
  serve([batch(61, 'Workshop', 8, 3, 0)]);
  serveWithdrawal(true);
  vi.stubGlobal('confirm', () => true);
  renderPage();

  const {section} = await typeCode(CODE);

  expect(await within(section).findByText('(admin-codes-withdraw-code-done-in-use)')).toBeVisible();
  // Neither message takes a parameter: nothing the answer holds could name the account.
  expect(within(section).getByRole('status').textContent).toBe('(admin-codes-withdraw-code-done-in-use)');
  vi.unstubAllGlobals();
});

test('a failed code withdrawal is said as an error and keeps what was typed', async () => {
  serve([]);
  server.use(http.post(WITHDRAWALS_URL, () => HttpResponse.json(
    {error: {code: 'rate_limited', message: 'Too many.'}}, {status: 429})));
  vi.stubGlobal('confirm', () => true);
  const client = createQueryClient();
  renderPage(client);

  const {section, input} = await typeCode(CODE);

  expect(await within(section).findByRole('alert')).toHaveTextContent('(adminconv-command-failed)');
  expect(within(section).getByRole('status')).toBeEmptyDOMElement();
  expect(input).toHaveValue(CODE);
  expect(placesHolding(client, CODE)).toEqual([]);
  vi.unstubAllGlobals();
});
