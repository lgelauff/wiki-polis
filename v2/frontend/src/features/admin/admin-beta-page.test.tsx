import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';

type Settings = components['schemas']['AdminSettings'];
const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const SETTINGS = url('/api/v1/admin/conversations/7/settings');
const text = (key: string) => testMessages[key]!;

/** The shared settings fixture, with this answer for the feature. */
async function serve({enabled = false, changeable = true, edit = true} = {}) {
  const base = ((await (await fetch(SETTINGS)).json()) as {data: Settings}).data;
  const settings = (on: boolean, open = changeable): Settings => ({
    ...base, capabilities: {...base.capabilities, edit},
    betaFeatures: [{key: 'arguments', enabled: on, changeable: open}],
  });
  server.use(http.get(SETTINGS, () => HttpResponse.json({data: settings(enabled)})));
  return settings;
}

function open(path = '/admin/conversations/7/settings/beta') {
  render(<QueryClientProvider client={createQueryClient()}>
    <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
  </QueryClientProvider>);
}

const box = () => screen.findByRole('checkbox', {name: text('admin-beta-use')}, {timeout: 10_000});
const save = () => fireEvent.click(screen.getByRole('button', {name: text('admin-save')}));

test('an organizer switches the feature on with Save, and a second Save changes nothing', async () => {
  const settings = await serve();
  const sent: unknown[] = [];
  server.use(http.put(url('/api/v1/admin/conversations/7/beta-features/arguments'), async ({request}) => {
    sent.push(await request.json());
    return HttpResponse.json({data: {changed: true, settings: settings(true)}});
  }));
  open();
  expect(await box()).not.toBeChecked();
  expect(screen.getByText(text('admin-beta-arguments-until'))).toBeVisible();
  fireEvent.click(await box());
  save();
  expect(await screen.findByText(text('admin-settings-saved'))).toBeVisible();
  expect(await box()).toBeChecked();
  save();
  expect(await screen.findByText(text('admin-settings-unchanged'))).toBeVisible();
  expect(sent).toEqual([{enabled: true}]);
});

test.each([
  ['a moderator', {enabled: true, edit: false}, 'admin-beta-arguments-until'],
  ['an organizer, once Arguments has started', {enabled: true, changeable: false}, 'admin-beta-arguments-locked'],
])('%s reads the answer and has no control', async (_who, answer, line) => {
  await serve(answer);
  open();
  expect(await screen.findByText(text('admin-beta-use'), {}, {timeout: 10_000})).toBeVisible();
  expect(screen.getByText(text('admin-settings-value-yes'))).toBeVisible();
  expect(screen.getByText(text(line))).toBeVisible();
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByRole('button', {name: text('admin-save')})).toBeNull();
});

test('a start of Arguments in the meantime is shown, not overwritten', async () => {
  const settings = await serve();
  server.use(http.put(url('/api/v1/admin/conversations/7/beta-features/arguments'), () => {
    server.use(http.get(SETTINGS, () => HttpResponse.json({data: settings(false, false)})));
    return HttpResponse.json({error: {code: 'beta_feature_locked', message: 'x'}}, {status: 409});
  }));
  open();
  fireEvent.click(await box());
  save();
  expect(await screen.findByText(text('admin-beta-arguments-locked'))).toBeVisible();
  expect(screen.queryByRole('checkbox')).toBeNull();
});

test('the organizers’ reasons keep the feature on, and the page says why', async () => {
  await serve({enabled: true});
  server.use(http.put(url('/api/v1/admin/conversations/7/beta-features/arguments'), () => HttpResponse.json(
    {error: {code: 'organizer_reasons_present', message: 'x'}}, {status: 409})));
  open();
  fireEvent.click(await box());
  save();
  expect(await screen.findByRole('alert')).toHaveTextContent(text('admin-beta-arguments-has-reasons'));
});

test('Content › Arguments takes an organizers’ reason in the beta only, and marks it in the list', async () => {
  const FEATURED = url('/api/v1/admin/conversations/7/featured-statements');
  const base = ((await (await fetch(FEATURED)).json()) as {data: components['schemas']['AdminFeaturedWorkspace']}).data;
  const row = {featuredId: 5, statementId: 11, text: 'Meet online.', systemSuggested: false, hidden: false, provenance: null,
    arguments: [] as components['schemas']['AdminFeaturedSelection']['arguments']};
  let add = false;
  server.use(
    http.get(FEATURED, () => HttpResponse.json({data: {...base, selected: [row],
      capabilities: {...base.capabilities, ...(add ? {addReasons: true} : {})}}})),
    http.post(url('/api/v1/admin/conversations/7/featured-selections/5/reasons'), async ({request}) => {
      const body = await request.json() as {side: 'pro' | 'con'; body: string};
      row.arguments = [{id: 31, ...body, proposerPseudonym: null, byOrganizers: true, hidden: false, createdAt: null}];
      return HttpResponse.json({data: {argumentId: 31, created: true}}, {status: 201});
    }),
  );
  const first = render(<QueryClientProvider client={createQueryClient()}>
    <MemoryRouter initialEntries={['/admin/conversations/7/content/arguments']}><App /></MemoryRouter>
  </QueryClientProvider>);
  await screen.findByText(text('featured-no-args'), {}, {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: text('admin-reason-heading')})).toBeNull();
  first.unmount();

  add = true;
  open('/admin/conversations/7/content/arguments');
  await screen.findByRole('heading', {name: text('admin-reason-heading')}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: text('conv-arg-col-against')}));
  const field = screen.getByRole('textbox');
  fireEvent.change(field, {target: {value: 'Less contact.'}});
  fireEvent.click(screen.getByRole('button', {name: text('conv-reasons-submit')}));
  expect(await screen.findByText(text('report-families-seed'), {exact: false})).toBeVisible();
  await waitFor(() => expect(field).toHaveValue(''));
  expect(row.arguments[0]).toMatchObject({side: 'con', body: 'Less contact.'});
});
