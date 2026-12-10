import {Suspense} from 'react';
import {QueryClientProvider, type QueryClient} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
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
const TITLE = 'Community strategy';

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
          <MessageProvider><AdminAccessCodesPage conversationId={7} /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const main = () => screen.getByRole('main');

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
