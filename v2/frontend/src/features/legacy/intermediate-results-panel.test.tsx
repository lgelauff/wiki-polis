import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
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
    breakingPoints: [],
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

test('completed packs open on demand with banded comparisons and the reporting floor', async () => {
  const opens: unknown[] = [];
  server.use(http.post(new URL('/api/v1/conversations/community-strategy/explore/packs', globalThis.location.origin).toString(),
    async ({request}) => {
      opens.push(await request.json());
      return HttpResponse.json({data: {floor: 10, answers: [
        {text: 'One', choice: 'agree', tally: {
          belowFloor: false, counts: {agree: null, pass: null, disagree: null, voters: {lower: 10, upper: 14}},
          percentages: {agree: {lower: 50, upper: 60}, pass: {lower: 30, upper: 40}, disagree: {lower: 10, upper: 20}},
        }},
        {text: 'Two', choice: 'pass', tally: {belowFloor: true, percentages: null, counts: null}},
        {text: 'Three', choice: 'disagree'},
      ]}});
    }));
  renderAsQqx();
  renderResults(results({packs: [1, 2]}));
  await openResultsTab('(conv-tab-results)');
  const second = await screen.findByRole('button', {name: '(conv-pack-number: 2)'});
  expect(opens).toEqual([]);
  fireEvent.click(second);
  const table = await screen.findByRole('table', {name: '(conv-pack-number: 2)'});
  expect(opens).toEqual([{number: 2, compare: true}]);
  expect(table).toHaveTextContent('(conv-pack-everyone)');
  expect(table).toHaveTextContent('(report-bar-shares-range: (results-percent-band: 50%, 60%)');
  expect(table).toHaveTextContent('(results-tally-few: 10)');
  expect(table).toHaveTextContent('(conv-pack-meta)');
  expect(table.querySelector('button')).toBeNull();
  expect(table.querySelector('caption')).toHaveFocus();
  expect(second).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(second);
  await waitFor(() => expect(second).toHaveAttribute('aria-expanded', 'false'));
  expect(table).not.toBeInTheDocument();
  expect(opens).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', {name: '(conv-pack-number: 1)'}));
  expect(await screen.findByRole('table', {name: '(conv-pack-number: 1)'})).toBeInTheDocument();
  expect(opens[1]).toEqual({number: 1, compare: true});
});
