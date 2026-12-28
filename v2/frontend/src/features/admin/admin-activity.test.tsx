import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {AdminActivity} from './admin-activity';

type Activity = components['schemas']['AdminActivity'];
const url = new URL('/api/v1/admin/conversations/7/activity', globalThis.location.origin).toString();
const activity: Activity = {
  informedVisible: true,
  points: [
    {day: '2026-08-01', joined: 0, explore: {responded: 0, responses: 0}, informed: {responded: 0, responses: 0}},
    {day: '2026-08-02', joined: 6, explore: {responded: 2, responses: 25}, informed: {responded: 0, responses: 0}},
    {day: '2026-08-05', joined: 12, explore: {responded: 9, responses: 50}, informed: {responded: 3, responses: 7}},
  ],
  events: [
    {at: '2026-08-02T01:00:00Z', kind: 'advance', actor: 'Operator', actorKind: 'account', phases: ['submission']},
    {at: '2026-08-02T02:00:00Z', kind: 'reminder', actor: null, actorKind: 'system', phases: []},
    {at: '2026-08-05T07:00:00Z', kind: 'pause', actor: null, actorKind: 'site_admin', phases: []},
  ],
};

function renderActivity(data: Activity | null) {
  server.use(http.get(url, () => data ? HttpResponse.json({data}) : new HttpResponse(null, {status: 503})));
  return render(<QueryClientProvider client={createQueryClient()}>
    <Suspense fallback={null}><MessageProvider locale="en"><AdminActivity conversationId={7} /></MessageProvider></Suspense>
  </QueryClientProvider>);
}

test('the plots and event markers share a UTC calendar axis, with details reachable by keyboard', async () => {
  const {container} = renderActivity(activity);
  const marker = await screen.findByRole('button', {name: 'Show 2 events starting on 2 Aug 2026'});
  expect(marker.style.insetInlineStart).toBe('25%');
  const plots = container.querySelectorAll('svg');
  expect(plots).toHaveLength(2);
  for (const plot of plots) {
    expect(plot.querySelector('line')).toHaveAttribute('x1', '25');
    expect(plot.querySelector('path')).toHaveAttribute('d', 'M0 100 H25 V50 H100 V0 H100');
  }
  fireEvent.click(marker);
  const popup = within(screen.getByRole('dialog'));
  expect(popup.getByText('Phase changed')).toBeVisible();
  expect(popup.getByText('Operator')).toBeVisible();
  expect(popup.getByText('Participant reminder sent')).toBeVisible();
  expect(popup.getByText('Automatic')).toBeVisible();
  expect(popup.getByRole('button', {name: 'Close'})).toHaveFocus();
  fireEvent.keyDown(popup.getByRole('button'), {key: 'Escape'});
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(marker).toHaveFocus();
  fireEvent.click(screen.getByRole('button', {name: 'Show 1 event starting on 5 Aug 2026'}));
  expect(screen.getByText('Site administrator')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Close'}));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('the accessible totals table separates the rounds but keeps consultation-wide joins', async () => {
  renderActivity(activity);
  fireEvent.click(await screen.findByText('View totals by date'));
  const last = within(screen.getByRole('row', {name: /5 Aug 2026/}));
  const cells = () => last.getAllByRole('cell').map((cell) => cell.textContent);
  expect(cells()).toEqual(['12', '9', '50']);
  fireEvent.change(screen.getByRole('combobox', {name: 'Voting round'}), {target: {value: 'informed'}});
  expect(cells()).toEqual(['12', '3', '7']);
});

test('a single day without upstream counts still shows joins without fabricated zero votes', async () => {
  const {container} = renderActivity({
    points: [{day: '2026-08-01', joined: 5, explore: null, informed: null}],
    events: [], informedVisible: false,
  });
  expect(await screen.findByText('Response totals for this round are unavailable.')).toBeVisible();
  expect(container.querySelectorAll('svg path')).toHaveLength(1);
  expect(container.querySelector('svg path')?.getAttribute('d')).not.toMatch(/NaN|Infinity/);
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('View totals by date'));
  expect(screen.getByRole('cell')).toHaveTextContent('5');
});

test('a failed history request leaves a local status message', async () => {
  renderActivity(null);
  expect(await screen.findByText('The activity history is unavailable.')).toBeVisible();
});
