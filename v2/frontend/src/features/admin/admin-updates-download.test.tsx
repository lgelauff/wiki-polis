import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {AdminUpdatesDownload} from './admin-updates-download';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';

const STATE_URL = new URL('/api/v1/admin/conversations/7/updates-download', globalThis.location.origin).toString();
const FILES_URL = new URL('/api/v1/admin/conversations/7/updates-downloads', globalThis.location.origin).toString();
const KEYS = ['heading', 'summary', 'purpose', 'counts', 'btn-csv', 'btn-talk', 'refused'].map((key) => `admin-updates-download-${key}`);
const text = (key: string, ...args: number[]) =>
  args.reduce((message, arg, index) => message.replace(`$${index + 1}`, String(arg)), testMessages[key]!);

type Seen = {body: unknown; csrf: string | null};
const saved: {name: string; href: string}[] = [];

beforeEach(() => {
  saved.length = 0;
  URL.createObjectURL = vi.fn(() => 'blob:made-here');
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push({name: this.download, href: this.getAttribute('href') ?? ''});
  });
});

afterEach(() => { vi.restoreAllMocks(); });

function serve(counts: {email: number; talk: number}, reply?: () => Response) {
  const seen: Seen[] = [];
  server.use(
    http.get(STATE_URL, () => HttpResponse.json({data: counts})),
    http.post(FILES_URL, async ({request}) => {
      const body = await request.json() as {file: string};
      seen.push({body, csrf: request.headers.get('X-CSRFToken')});
      return reply ? reply() : new HttpResponse('file-content', {headers: {
        'Content-Type': body.file === 'csv' ? 'text/csv' : 'text/plain',
        'Content-Disposition': `attachment; filename="server-name-${body.file}-20261210T030405Z"`,
      }});
    }),
  );
  return seen;
}

async function renderOpen(client = createQueryClient()) {
  const view = render(
    <QueryClientProvider client={client}>
      <Suspense fallback={null}>
        <MessageProvider locale="en"><AdminUpdatesDownload conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  const details = await waitFor(() => {
    const found = view.container.querySelector('details');
    expect(found?.querySelector('summary')?.textContent).toBe(text('admin-updates-download-summary'));
    return found!;
  });
  details.open = true;
  fireEvent(details, new Event('toggle'));
  return view.container;
}

const fileButton = (container: HTMLElement, file: string) =>
  container.querySelector<HTMLButtonElement>(`button[data-file="${file}"]`);

test('every message of the section exists', () => {
  expect(KEYS.filter((key) => !testMessages[key])).toEqual([]);
});

test('folded, it reads nothing; opened, it shows the purpose, the counts and two buttons', async () => {
  let reads = 0;
  serve({email: 4, talk: 5});
  server.use(http.get(STATE_URL, () => { reads += 1; return HttpResponse.json({data: {email: 4, talk: 5}}); }));
  const view = render(
    <QueryClientProvider client={createQueryClient()}>
      <MessageProvider locale="en"><AdminUpdatesDownload conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(view.container.querySelector('summary')?.textContent).toBeTruthy());
  expect(reads).toBe(0);
  expect(view.container.querySelectorAll('button')).toHaveLength(0);
  const details = view.container.querySelector('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  await waitFor(() => expect(view.container.querySelectorAll('button')).toHaveLength(2));
  expect(reads).toBe(1);
  expect(await screen.findByText(text('admin-updates-download-purpose'))).toBeTruthy();
  expect(screen.getByText(text('admin-updates-download-counts', 4, 5))).toBeTruthy();
  const [csv, talk] = [fileButton(view.container, 'csv')!, fileButton(view.container, 'talk_list')!];
  expect(csv.textContent).toBe(text('admin-updates-download-btn-csv'));
  expect(talk.textContent).toBe(text('admin-updates-download-btn-talk'));
  // Both buttons point at the purpose and the counts.
  const described = document.getElementById(csv.getAttribute('aria-describedby')!)!;
  expect(talk.getAttribute('aria-describedby')).toBe(csv.getAttribute('aria-describedby'));
  expect(described.querySelectorAll('p')).toHaveLength(2);
  // Counts only: no table and no list of people.
  expect(view.container.querySelector('table, ul, ol')).toBeNull();
});

test.each(['csv', 'talk_list'])('the %s button posts with the CSRF token and saves under the server\'s name', async (file) => {
  const seen = serve({email: 4, talk: 5});
  const container = await renderOpen();
  await waitFor(() => expect(fileButton(container, file)).not.toBeNull());
  fireEvent.click(fileButton(container, file)!);
  await waitFor(() => expect(saved).toHaveLength(1));
  expect(seen).toEqual([{body: {file}, csrf: 'test-csrf-token'}]);
  expect(saved[0]).toEqual({name: `server-name-${file}-20261210T030405Z`, href: 'blob:made-here'});
  expect(vi.mocked(URL.createObjectURL).mock.calls[0]![0]).toBeInstanceOf(Blob);
  // The link is gone and the copy in memory is released.
  expect(container.ownerDocument.querySelector('a[download]')).toBeNull();
  await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:made-here'), {timeout: 3000});
});

test('after a download the file is in no query or mutation state', async () => {
  serve({email: 4, talk: 5});
  const client = createQueryClient();
  const container = await renderOpen(client);
  await waitFor(() => expect(fileButton(container, 'csv')).not.toBeNull());
  fireEvent.click(fileButton(container, 'csv')!);
  await waitFor(() => expect(saved).toHaveLength(1));
  const mutations = client.getMutationCache().getAll();
  await waitFor(() => expect(mutations.map((mutation) => mutation.state.status)).toEqual(['success']));
  expect(mutations.map((mutation) => mutation.state.data)).toEqual([undefined]);
  const held = JSON.stringify(client.getQueryCache().getAll().map((query) => query.state.data));
  expect(client.getQueryCache().getAll().some((query) => query.state.data instanceof Blob)).toBe(false);
  expect(held).not.toContain('file-content');
});

test('a channel nobody agreed to has no file to offer', async () => {
  serve({email: 2, talk: 0});
  const container = await renderOpen();
  await waitFor(() => expect(fileButton(container, 'csv')).not.toBeNull());
  expect(fileButton(container, 'talk_list')).toBeNull();
});

test('with nobody at all there is no button', async () => {
  serve({email: 0, talk: 0});
  const container = await renderOpen();
  expect(await screen.findByText(text('admin-updates-download-counts', 0, 0))).toBeTruthy();
  expect(container.querySelectorAll('button')).toHaveLength(0);
});

test.each([
  [403, 'forbidden', 'admin-updates-download-refused'],
  [401, 'unauthorized', 'admin-updates-download-refused'],
  [500, 'internal_error', 'adminconv-command-failed'],
])('a download that fails with %i saves nothing and says why', async (status, code, key) => {
  serve({email: 4, talk: 5}, () => HttpResponse.json({error: {code, message: 'server text'}}, {status}));
  const container = await renderOpen();
  await waitFor(() => expect(fileButton(container, 'csv')).not.toBeNull());
  fireEvent.click(fileButton(container, 'csv')!);
  await waitFor(() => expect(container.querySelector('.admin-error')?.textContent).toBe(text(key)));
  expect(saved).toEqual([]);
  expect(URL.createObjectURL).not.toHaveBeenCalled();
});

test('counts that are refused say who may download', async () => {
  serve({email: 4, talk: 5});
  server.use(http.get(STATE_URL, () => HttpResponse.json({error: {code: 'forbidden', message: 'server text'}}, {status: 403})));
  const container = await renderOpen();
  await waitFor(() => expect(container.querySelector('.admin-error')?.textContent).toBe(text('admin-updates-download-refused')));
  expect(fileButton(container, 'csv')).toBeNull();
});
