import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, useLocation} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {adminCatalogFixture} from '../../test/handlers';
import {server} from '../../test/server';
import {foreground, palette, type Label} from './consultation-labels';

type Catalog = components['schemas']['AdminCatalog'];
type Row = Catalog['conversations'][number];

const root = new URL('/api/v1/admin', globalThis.location.origin).toString();
const shared: Label = {id: 1, name: 'Pilot 2026', colour: 'blue', kind: 'shared', description: 'First group'};
const privateLabel: Label = {id: 2, name: 'Check data', colour: 'gold', kind: 'site_admin', description: ''};

function row(id: number, labels: Label[], participants: 20 | 50 | 100 | null): Row {
  return {...adminCatalogFixture().conversations[0]!, id, labels, title: `Consultation ${id}`,
    automaticLabels: {phases: ['submission'], sizes: participants ? {
      participants, statements: null, responses: null, takenAt: '2026-01-03T09:30:00Z',
    } : null}};
}

function Where() {
  const {search} = useLocation();
  return <output data-testid="search">{search}</output>;
}

function open(path = '/site-admin') {
  render(<QueryClientProvider client={createQueryClient()}>
    <MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>
  </QueryClientProvider>);
}

async function dashboard(...rows: Row[]) {
  const catalog = {...adminCatalogFixture(), labels: [shared, privateLabel], conversations: rows};
  server.use(http.get(root, () => HttpResponse.json({data: catalog})));
  open('/site-admin?uselang=en');
  await screen.findByRole('heading', {name: 'All consultations'});
  return catalog;
}

const receipt = (catalog: Catalog, labelId: number | null = null) =>
  HttpResponse.json({data: {catalog, labelId}});
const chip = (name: string) => screen.getAllByRole('button', {name: `Filter by label: ${name}`})[0]!;
const rows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1);
const key = (element: Element, value: string) => fireEvent.keyDown(element, {key: value});

test('both kinds, automatic phases, size timestamp, unavailable counts and combined URL filters', async () => {
  await dashboard(row(1, [shared, privateLabel], 50), row(2, [shared], 100),
    row(3, [privateLabel], 20), row(4, [], null));
  expect(chip('Pilot 2026')).toHaveClass('consultation-label--shared');
  expect(chip('Pilot 2026')).toHaveAttribute('title', 'First group');
  expect(chip('Check data')).toHaveClass('consultation-label--site_admin');
  expect(chip('Check data').querySelector('svg title')).toHaveTextContent('Visible to site admins only');
  expect(chip('active: explore')).toHaveClass('consultation-label--automatic');
  expect(chip('participants: 50+')).toHaveAttribute('aria-description', 'automatic label');
  expect(chip('participants: 50+').title).toMatch(/Set automatically: participants.*2026.*09:30/);
  const missing = within(rows()[3]!);
  expect(missing.getByText('counts unavailable')).toBeVisible();
  expect(missing.queryByText(/^participants:/)).toBeNull();

  fireEvent.click(chip('participants: 50+'));
  expect(rows()).toHaveLength(2);
  expect(chip('participants: 100+')).toBeVisible();
  fireEvent.click(chip('Check data'));
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent('Consultation 1');
  const search = new URLSearchParams(screen.getByTestId('search').textContent!);
  expect(search.getAll('label')).toEqual(['auto:participants:50', 'Check data']);
  expect(search.get('uselang')).toBe('en');
  fireEvent.click(screen.getByRole('button', {name: 'Clear label filters'}));
  expect(rows()).toHaveLength(4);
  fireEvent.click(chip('Pilot 2026'));
  fireEvent.click(chip('Check data'));
  expect(rows()).toHaveLength(1);
});

test('keyboard search, apply and remove preserve focus and use the replacement endpoint', async () => {
  const data = await dashboard(row(1, [shared], 50));
  const requests: number[][] = [];
  server.use(http.put(`${root}/conversations/1/labels`, async ({request}) => {
    const {labelIds, expectedLabelIds} = await request.json() as components['schemas']['AdminLabelSet'];
    expect(expectedLabelIds).toEqual(requests.at(-1) ?? [1]);
    requests.push(labelIds);
    return receipt({...data, conversations: [row(1, data.labels.filter((l) => labelIds.includes(l.id)), 50)]});
  }));
  const trigger = screen.getByRole('button', {name: 'Labels — Consultation 1'});
  fireEvent.click(trigger);
  const input = screen.getByRole('searchbox');
  expect(input).toHaveFocus();
  expect(screen.getByRole('menuitemcheckbox', {name: 'Pilot 2026, shared label'})).toHaveAttribute('aria-checked', 'true');
  fireEvent.change(input, {target: {value: 'Check'}});
  const item = screen.getByRole('menuitemcheckbox', {name: 'Check data, site-admin label'});
  expect(screen.getAllByRole('menuitemcheckbox')).toHaveLength(1);
  key(input, 'ArrowDown');
  expect(item).toHaveFocus();
  key(item, ' ');
  await waitFor(() => expect(item).toHaveAttribute('aria-checked', 'true'));
  expect(item).toHaveFocus();
  key(item, ' ');
  await waitFor(() => expect(item).toHaveAttribute('aria-checked', 'false'));
  expect(requests).toEqual([[1, 2], [1]]);
  key(item, 'Escape');
  expect(trigger).toHaveFocus();
  expect(screen.queryByRole('searchbox')).toBeNull();
});

test.each(['shared', 'site_admin'] as const)('create and apply a %s label from typed text', async (kind) => {
  const data = await dashboard(row(1, [], null));
  const sent: unknown[] = [];
  const name = '<tag>';
  server.use(http.post(`${root}/labels`, async ({request}) => {
    const body = await request.json() as components['schemas']['AdminLabelCreate'];
    sent.push(body);
    const label = {...body, id: 3, description: ''};
    return receipt({...data, labels: [...data.labels, label], conversations: [row(1, [label], null)]}, 3);
  }));
  fireEvent.click(screen.getByRole('button', {name: 'Labels — Consultation 1'}));
  const input = screen.getByRole('searchbox');
  fireEvent.change(input, {target: {value: name}});
  const action = screen.getByRole('menuitem', {
    name: kind === 'shared' ? 'Create shared label “<tag>”' : 'Create site-admin label “<tag>”',
  });
  key(input, kind === 'shared' ? 'ArrowDown' : 'ArrowUp');
  expect(action).toHaveFocus();
  key(action, ' ');
  await waitFor(() => expect(chip(name)).toHaveTextContent(name));
  expect(sent).toEqual([{name, kind, conversationId: 1, colour: expect.any(String)}]);
  expect(document.querySelector('tag')).toBeNull();
});

test('manager confirms disclosure and deletion and uses the full unfiltered assignment count', async () => {
  const data = await dashboard(row(1, [shared, privateLabel], 50), row(2, [privateLabel], 20));
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
  const sent: unknown[] = [];
  server.use(http.put(`${root}/labels/2`, async ({request}) => {
    const body = await request.json() as components['schemas']['AdminLabelUpdate'];
    sent.push(body);
    const changed = {...privateLabel, ...body};
    return receipt({...data, labels: [shared, changed], conversations: [
      row(1, [shared, changed], 50), row(2, [changed], 20),
    ]}, 2);
  }), http.delete(`${root}/labels/2`, () => receipt({...data, labels: [shared],
    conversations: [row(1, [shared], 50), row(2, [], 20)]})));
  fireEvent.click(chip('Pilot 2026'));
  fireEvent.click(screen.getByRole('heading', {name: 'Labels'}).closest('summary')!);
  fireEvent.click(screen.getByRole('button', {name: 'Edit — Check data'}));
  fireEvent.change(screen.getByLabelText('Label name'), {target: {value: 'Published'}});
  fireEvent.change(screen.getByLabelText('Visibility'), {target: {value: 'shared'}});
  fireEvent.change(screen.getByLabelText('Colour'), {target: {value: 'lime'}});
  fireEvent.change(screen.getByLabelText('Description (optional)'), {target: {value: 'Public note'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('organizers and moderators'));
  expect(sent).toEqual([]);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  fireEvent.click(await screen.findByRole('button', {name: 'Delete label — Published'}));
  expect(sent).toEqual([{name: 'Published', kind: 'shared', colour: 'lime', description: 'Public note', shareConfirmed: true}]);
  expect(confirm).toHaveBeenLastCalledWith('Delete “Published” from 2 consultations?');
  await waitFor(() => expect(screen.queryByRole('button', {name: 'Delete label — Published'})).toBeNull());
  // Its button is gone: focus goes to the next label, and the deletion is said.
  await waitFor(() => expect(screen.getByRole('button', {name: 'Edit — Pilot 2026'})).toHaveFocus());
  expect(document.querySelector('.admin-shell__announcer[aria-live="polite"]')).toHaveTextContent('Published');
});

test('editing a filtered label follows its ID and preserves the other URL filters', async () => {
  const data = await dashboard(row(1, [shared], 50), row(2, [], 50), row(3, [shared], 20));
  const renamed = {...shared, name: 'auto:submission'};
  server.use(
    http.put(`${root}/labels/1`, () => receipt({...data, labels: [renamed, privateLabel],
      conversations: [row(1, [renamed], 50), row(2, [], 50), row(3, [renamed], 20)]}, 1)),
    http.delete(`${root}/labels/1`, () => receipt({...data, labels: [privateLabel],
      conversations: [row(1, [], 50), row(2, [], 50), row(3, [], 20)]})),
  );
  fireEvent.click(chip('participants: 50+'));
  fireEvent.click(chip('Pilot 2026'));
  fireEvent.click(screen.getByRole('heading', {name: 'Labels'}).closest('summary')!);
  fireEvent.click(screen.getByRole('button', {name: 'Edit — Pilot 2026'}));
  fireEvent.change(screen.getByLabelText('Label name'), {target: {value: renamed.name}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  const params = () => new URLSearchParams(screen.getByTestId('search').textContent!);
  await waitFor(() => expect(params().getAll('label')).toEqual(['auto:participants:50', 'manual:auto:submission']));
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent('Consultation 1');
  vi.spyOn(window, 'confirm').mockReturnValueOnce(true);
  fireEvent.click(screen.getByRole('button', {name: 'Delete label — auto:submission'}));
  await waitFor(() => expect(params().getAll('label')).toEqual(['auto:participants:50']));
  expect(params().get('uselang')).toBe('en');
  expect(rows()).toHaveLength(2);
});

test.each(['/admin', '/site-admin'])('a stale bookmark on %s shows a way back to all consultations', async (path) => {
  const item = row(1, [shared], 20);
  const conversation = {...item, role: 'Organizer', openFlags: 1, pendingStatements: 0,
    links: {...item.links, overview: item.links.manage}};
  const data = {...adminCatalogFixture(), labels: [shared], conversations: [conversation]};
  server.use(
    http.get(root, () => HttpResponse.json({data})),
    http.get(`${root}/home`, () => HttpResponse.json({data})),
    http.get(`${root}/tasks`, () => HttpResponse.json({data: {1: {pendingStatements: 0, openFlags: 1}}})),
  );
  open(`${path}?label=Former`);
  expect(await screen.findByText(/No consultations match.*Former/)).toBeVisible();
  expect(screen.queryByRole('link', {name: 'Consultation 1'})).toBeNull();
  const tasks = within(await screen.findByRole('region', {name: 'Tasks across all consultations you manage'}));
  expect(await tasks.findByRole('link', {name: 'Review 1 flag'})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Clear label filters'}));
  expect(screen.getByRole('link', {name: 'Consultation 1'})).toBeVisible();
});

test('organizer home applies a bookmark and offers only filtering', async () => {
  const make = (id: number, labels: Label[]) => ({...row(id, labels, 20), role: 'Organizer',
    openFlags: 0, pendingStatements: 0, links: {overview: '/admin/conversations/1'}});
  server.use(http.get(`${root}/home`, () => HttpResponse.json({data: {
    conversations: [make(1, [shared]), make(2, [])], links: {self: '/api/v1/admin/home', siteAdminDashboard: null},
  }})));
  open('/admin?label=Pilot+2026');
  await screen.findByRole('link', {name: 'Consultation 1'});
  expect(chip('Pilot 2026')).toHaveClass('consultation-label--shared');
  expect(screen.queryByRole('link', {name: 'Consultation 2'})).toBeNull();
  expect(screen.queryByRole('button', {name: /^Labels/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Clear label filters'}));
  expect(screen.getByRole('link', {name: 'Consultation 2'})).toBeVisible();
});

test('every shared label has at least 4.5:1 text contrast', () => {
  const luminance = (hex: string) => [1, 3, 5].reduce((sum, i, index) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    const channel = v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    return sum + channel * [0.2126, 0.7152, 0.0722][index]!;
  }, 0);
  for (const colour of Object.values(palette)) {
    const bg = luminance(colour);
    const fg = luminance(foreground(colour));
    expect((Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05)).toBeGreaterThanOrEqual(4.5);
  }
});
