import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {Suspense} from 'react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {AdminLogPage} from './admin-log-page';
import {csv} from '../../csv';

type Audit = components['schemas']['AdminAudit'];
const endpoint = new URL('/api/v1/admin/conversations/7/audit', globalThis.location.origin).toString();
const data: Audit = {
  categories: ['moderation', 'roles'], actors: [{id: 4, name: 'Editor'}],
  publicModeration: false, limited: false, page: 1, hasNext: true,
  events: [{
    actor: 'Editor', actorKind: 'account', at: '2026-10-12T12:30:00Z',
    category: 'moderation', targetId: '0', targetType: 'statement',
    action: 'StatementRejected', outcome: 'ok',
  }],
};

function show() {
  render(<QueryClientProvider client={createQueryClient()}>
    <MemoryRouter><Suspense fallback={null}><MessageProvider locale="en">
      <AdminLogPage conversationId={7} />
    </MessageProvider></Suspense></MemoryRouter>
  </QueryClientProvider>);
}

test('person and category filters page together, exporting exactly the visible rows', async () => {
  const calls: string[] = [];
  server.use(http.get(endpoint, ({request}) => {
    const params = new URL(request.url).searchParams;
    calls.push(params.toString());
    const page = Number(params.get('page'));
    return HttpResponse.json({data: {...data, page, hasNext: page === 1,
      events: page === 1 ? data.events : [{...data.events[0], targetId: '8'}]}});
  }));
  show();
  expect(await screen.findByText('Statement #1')).toBeVisible();
  expect(screen.getByText('Statement rejected')).toBeVisible();
  fireEvent.click(screen.getByText('Transparency'));
  expect(screen.getByText(/Until the consultation closes/)).toBeVisible();
  expect(screen.getByText(/Individual code withdrawals/)).toBeVisible();
  expect(screen.getByRole('link', {name: 'Moderation log'})).toHaveAttribute('href', '/c/community-strategy/log');
  const select = (name: string, value: string) =>
    fireEvent.change(screen.getByRole('combobox', {name}), {target: {value}});
  select('Category', 'moderation');
  await waitFor(() => expect(screen.getByRole('combobox', {name: 'Category'})).toHaveValue('moderation'));
  select('Who', '4');
  await waitFor(() => expect(screen.getByRole('combobox', {name: 'Who'})).toHaveValue('4'));
  fireEvent.click(screen.getByText('Older actions'));
  expect(await screen.findByText('Statement #9')).toBeVisible();
  expect(Object.fromEntries(new URLSearchParams(calls.at(-1)))).toEqual({actor: '4', category: 'moderation', page: '2'});

  const blobs: Blob[] = [];
  Object.assign(URL, {createObjectURL: (blob: Blob) => { blobs.push(blob); return 'blob:log'; }, revokeObjectURL: vi.fn()});
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const count = calls.length;
  fireEvent.click(screen.getByText('Download this page as CSV'));
  expect(click).toHaveBeenCalledOnce();
  click.mockRestore();
  expect(await blobs[0]!.text()).toBe(
    'time_utc,actor,actor_kind,category,action,target_type,target_id,outcome\r\n'
    + '2026-10-12T12:30:00Z,Editor,account,moderation,StatementRejected,statement,8,ok\r\n');
  expect(calls).toHaveLength(count);
  select('Category', 'roles');
  await screen.findByText('Statement #1');
  expect(Object.fromEntries(new URLSearchParams(calls.at(-1)))).toEqual({category: 'roles', page: '1'});
});

test('the public filter omits the time column and distinguishes the automatic actor', async () => {
  server.use(http.get(endpoint, () => HttpResponse.json({data: {...data, limited: true, publicModeration: true,
    events: [{...data.events[0], at: null, actor: null, actorKind: 'system'}]}})));
  show();
  const table = within(await screen.findByRole('table'));
  expect(table.queryByText('When')).toBeNull();
  expect(table.getByText('Automatic')).toBeVisible();
  expect(screen.getByText(/Published decisions omit times/)).toBeVisible();
});

test('CSV quotes multiline names and prevents spreadsheet formula execution', () => {
  expect(csv([['=123', ' @test', 'a,"b"\nc', null]])).toBe("'=123,' @test,\"a,\"\"b\"\"\nc\",\r\n");
});

test('a failed request keeps the page and its filters, and can be tried again', async () => {
  let broken = false;
  const calls: string[] = [];
  server.use(http.get(endpoint, ({request}) => {
    calls.push(new URL(request.url).search);
    return broken ? HttpResponse.json({error: {code: 'server_error', message: 'x'}}, {status: 500})
      : HttpResponse.json({data});
  }));
  show();
  await screen.findByText('Statement #1');
  broken = true;
  fireEvent.change(screen.getByRole('combobox', {name: 'Category'}), {target: {value: 'roles'}});

  const alert = await screen.findByRole('alert', {}, {timeout: 10_000});
  expect(screen.getByRole('heading', {level: 1})).toBeVisible();
  expect(screen.getByRole('combobox', {name: 'Category'})).toHaveValue('roles');
  // The rows of the other filter are not passed off as this one's.
  expect(screen.queryByText('Statement #1')).toBeNull();

  broken = false;
  fireEvent.click(within(alert).getByRole('button'));
  expect(await screen.findByText('Statement #1')).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(calls.at(-1)).toContain('category=roles');
}, 20_000);
