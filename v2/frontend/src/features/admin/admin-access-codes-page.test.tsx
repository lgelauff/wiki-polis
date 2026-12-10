import {Suspense} from 'react';
import {QueryClientProvider, type QueryClient} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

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
    introHtml: '', outroHtml: '', accessPolicy: 'invite_only',
    gated: true, gatingType: 'voucher', announce: false, information: false,
    resultsShared: false, showUsernames: false, accessRequestText: null,
    phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation',
    polisId: 'polis-community-strategy',
  },
  recommendations: {tier: 'medium', tiers: [
    {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8}},
  ]},
  eligibility: {configured: false, eventId: '', label: null, policy: null},
  capabilities: {edit: true, switchDemo: false},
  locks: {gated: false, gatingType: false, showUsernames: false},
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

  await screen.findByText('Workshop', {exact: false}, {timeout: 10_000});
  expect(rows()).toHaveLength(2);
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

test.each([
  ['a moderator', {manage: false}],
  ['anyone while access is not by code', {gatingType: 'invite_only' as const}],
])('%s gets the counts and no form', async (_who, options) => {
  serve([batch(61, 'Workshop')], options);
  renderPage();

  await screen.findByText('Workshop', {exact: false}, {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: '(admin-codes-import-heading)'})).toBeNull();
  expect(within(main()).queryAllByRole('textbox')).toEqual([]);
});
