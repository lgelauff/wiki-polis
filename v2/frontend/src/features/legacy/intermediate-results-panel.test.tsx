import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

type Results = components['schemas']['IntermediateResults'];

const STATEMENTS = ['Shared maintenance matters.', 'Centralize every budget.', 'Local autonomy matters.'];

function results(overrides: Partial<Results> = {}): Results {
  return {
    slug: 'community-strategy', title: 'Community strategy', state: 'ready', participantCount: {lower: 0, upper: 4}, smallSample: true,
    consensus: [{choice: 'agree', statement: STATEMENTS[0]!, percentage: {lower: 80, upper: 90}}, {choice: 'disagree', statement: STATEMENTS[1]!, percentage: {lower: 0, upper: 10}}],
    // The server's own labels, deliberately not what the catalogue says.
    groups: [
      {label: 'SERVER GROUP A', positions: [{choice: 'agree', statement: STATEMENTS[2]!, percentage: {lower: 90, upper: 100}}]},
      {label: 'SERVER GROUP B', positions: []},
    ],
    links: {self: '/api/v1/conversations/community-strategy/intermediate-results', conversation: '/c/community-strategy'},
    ...overrides,
  } as Results;
}

function renderResults(data: Results) {
  server.use(http.get(new URL('/api/v1/conversations/community-strategy/intermediate-results', globalThis.location.origin).toString(),
    () => HttpResponse.json({data})));
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The tab bar renders before the catalogue-driven panels; open the intermediate results tab. */
async function openResultsTab(name: string | RegExp) {
  fireEvent.click(await screen.findByRole('tab', {name}));
}

test.each([
  ['ready, small sample', results()],
  ['pending', results({state: 'pending', participantCount: null})],
])('under qqx, the intermediate results carry no English: %s', async (_name, data) => {
  renderAsQqx();
  renderResults(data);
  await openResultsTab('(conv-tab-results)');
  await screen.findByRole('heading', {name: /\(conv-results-heading\)/});

  // Catches hardcoded copy, the raw vote choice, and the server's group labels.
  expect(untranslatedCopy([document.querySelector('.results-section')], STATEMENTS)).toEqual([]);
});

test('pending results use a neutral availability message', async () => {
  // Under qqx the message renders as its key, so this follows the wiring, not the wording.
  renderAsQqx();
  renderResults(results({state: 'pending', consensus: [], groups: []}));
  await openResultsTab('(conv-tab-results)');
  expect(await screen.findByText('(conv-results-unavailable)')).toBeVisible();
});

test('groups are numbered from the catalogue, and the sample warning is one sentence', async () => {
  // Under qqx every message renders as its key with its values, so these assertions follow
  // the wiring (which message, which value) and not the English wording.
  renderAsQqx();
  renderResults(results());
  await openResultsTab('(conv-tab-results)');
  await screen.findByText('(conv-consensus-label)');

  // Catches the heading and the participant count running together in the accessible name:
  // the gap between them on screen is a CSS margin, which a screen reader does not hear.
  expect(screen.getByRole('heading', {name: '(conv-results-heading) (results-participant-range: (results-count-under: 5))'})).toBeVisible();

  // Catches the server's label rendering instead of the catalogue's, and a group numbered
  // off by one.
  const headings = [...document.querySelectorAll('.results-group-heading')].map((node) => node.textContent);
  expect(headings).toEqual(['(report-group-label: 1)', '(report-group-label: 2)']);
  // Catches the group count not reaching the message that pluralises on it.
  expect(screen.getByText('(conv-groups-found: 2)')).toBeVisible();
  // Catches the sample warning being split or assembled from more than one message.
  expect(document.querySelector('.notice-low-n')?.textContent).toBe('(results-small-sample-notice)');
  expect(screen.getByText('(conv-results-quoted: Shared maintenance matters.)')).toBeVisible();
});

test('every percentage is a band, written by one message with both edges', async () => {
  renderAsQqx();
  renderResults(results());
  await openResultsTab('(conv-tab-results)');
  await screen.findByText('(conv-consensus-label)');

  // Catches a whole percent, a band drawn as a bare dash, and an edge formatted without
  // its percent sign. The message is plain text, so a screen reader reads what is shown.
  const shares = [...document.querySelectorAll('.results-pct')].map((node) => node.textContent);
  expect(shares).toEqual([
    '(results-percent-band: 80%, 90%)',
    '(results-percent-band: 0%, 10%)',
    '(results-percent-band: 90%, 100%)',
  ]);
  for (const node of document.querySelectorAll('.results-pct')) {
    expect(node).not.toHaveAttribute('aria-hidden');
    expect(node).not.toHaveAttribute('aria-label');
  }
});
