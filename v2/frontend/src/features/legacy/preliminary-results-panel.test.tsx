import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {LegacyPreliminaryResultsPanel} from './preliminary-results-panel';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {renderAsQqx} from '../../test/i18n';
import {server} from '../../test/server';

type Statement = components['schemas']['ResultsReport']['statements'][number];

type Tally = NonNullable<Statement['informed']>;

/** The band the server puts a share in before the final report (reporting_rules.percent_band). */
const band = (percent: number) => {
  const lower = Math.min(Math.floor(percent / 10) * 10, 90);
  return {lower, upper: lower + 10};
};

/** A tally as the preliminary results carry it: bands, no counts. */
const banded = (agree: number, pass: number, disagree: number): Tally => ({
  counts: null, percentages: {agree: band(agree), pass: band(pass), disagree: band(disagree)}, belowFloor: false,
});

function statement(id: number, viewerChoice: Statement['viewerChoice']): Statement {
  return {
    statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}`, originalStatement: null,
    // The preliminary view is one round: no initial tally and no shift.
    initial: null, informed: banded(40, 30, 30),
    number: null, agreementShift: null, clearMajority: null, viewerChoice, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

function serveResults(statements: Statement[], personalLens = false) {
  server.use(http.get(new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy', publication: 'preliminary', resultsAvailable: true,
    openedAt: '2026-05-01T12:00:00Z', closedAt: null,
    context: {phase: 'Informed vote', status: 'provisional', method: 'Live comparison.'},
    participation: {initialRound: null, informedRound: 10, matchedRounds: null},
    dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens, responseFloor: 10},
    moderation: {excludedStatements: 0, excludedParticipants: 0},
    statements,
    opinionGroups: [],
    viewer: {participating: true, pseudonym: 'quiet-otter', revealState: null},
    links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
}

function renderPanel(locale = 'en', client = createQueryClient()) {
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale={locale}><LegacyPreliminaryResultsPanel slug="community-strategy" /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('a refused workspace refresh removes the previous reader’s results', async () => {
  const client = createQueryClient();
  serveResults([{...statement(1, 'agree'), informed: banded(90, 0, 10)}], true);
  renderPanel('en', client);
  await screen.findAllByText('Statement 1');
  server.use(http.get('/api/v1/conversations/community-strategy/results', () =>
    HttpResponse.json({error: {code: 'forbidden', message: 'No access'}}, {status: 403})));
  await act(() => client.invalidateQueries({queryKey: ['results-report']}));
  expect(await screen.findByRole('alert')).toHaveTextContent(testMessages['results-join-required']!);
  expect(screen.queryAllByText('Statement 1')).toHaveLength(0);
});

test('no own-vote line on the results, even for a participant with a recorded choice', async () => {
  serveResults([{...statement(1, 'agree'), informed: banded(90, 0, 10)}]);
  renderPanel();
  await screen.findAllByText('Statement 1');

  expect(document.querySelector('.p6-my-vote')).toBeNull();
});

test('preliminary results rank the informed-vote clear majority and contention without phase comparisons', async () => {
  const rows = [
    {...statement(1, null), informed: banded(10, 10, 80), clearMajority: {round: 'informed' as const, side: 'against' as const}},
    {...statement(2, null), informed: banded(85, 5, 10), clearMajority: {round: 'informed' as const, side: 'for' as const}},
    {...statement(3, null), informed: banded(45, 10, 45)},
    {...statement(4, null), informed: banded(25, 10, 65)},
  ];
  serveResults(rows);
  renderPanel();

  const heading = await screen.findByRole('heading', {name: testMessages['report-clear-majority']!});
  const majoritySection = heading.closest<HTMLElement>('.report-section')!;
  // Agree first, then disagree, each with its own mark; nothing the server did not list.
  const listed = Array.from(majoritySection.querySelectorAll('.report-stmt-text'));
  expect(listed.map((node) => node.firstChild?.textContent)).toEqual(['Statement 2', 'Statement 1']);
  expect(listed[0]!.querySelector('.report-clear-majority-mark--for')).not.toBeNull();
  expect(listed[1]!.querySelector('.report-clear-majority-mark--against')).not.toBeNull();
  expect(within(majoritySection).queryByText('Statement 3')).not.toBeInTheDocument();

  const divisive = screen.getByRole('heading', {name: 'Most divisive'});
  const contentionSection = divisive.closest<HTMLElement>('.report-section')!;
  expect(within(contentionSection).getByText('Statement 3')).toBeVisible();
  expect(within(contentionSection).queryByText('Statement 2')).not.toBeInTheDocument();
  const symbol = screen.getByRole('img', {name: 'Informed opinion'});
  fireEvent.click(symbol);
  expect(symbol).toHaveFocus();
  expect(symbol).toHaveAttribute('data-name', 'Informed opinion');
  expect(screen.queryByRole('img', {name: 'Explore'})).toBeNull();
  expect(screen.queryByRole('columnheader', {name: 'Initial vote'})).not.toBeInTheDocument();
  expect(screen.queryByRole('columnheader', {name: 'Shift'})).not.toBeInTheDocument();
});

test('under qqx, each percentage is a band in the label and the tooltip, and the bar is drawn from the band middles', async () => {
  // 63%, 13% and 25% as the server bands them. Under qqx every message renders as its key
  // with its values, so this follows the wiring and not the wording. The server lists at
  // 70% before the final report, never inside the 60-70% band (#699), so this one is listed
  // as divisive only.
  renderAsQqx();
  serveResults([{...statement(1, null), informed: banded(63, 13, 25)}]);
  renderPanel('qqx');
  await screen.findByRole('heading', {name: '(report-most-divisive)'});

  const agree = '(results-percent-band: 60%, 70%)';
  const pass = '(results-percent-band: 10%, 20%)';
  const disagree = '(results-percent-band: 20%, 30%)';
  expect(screen.getAllByText(`(report-bar-shares-no-count: ${agree}, ${disagree}, ${pass})`)).toHaveLength(1);
  expect(screen.getAllByTitle(`(report-bar-title: ${agree}, ${disagree}, ${pass})`)).toHaveLength(1);
  // Middles 65, 25 and 15 add up to 105 and are scaled to fill the bar.
  const widths = (name: string) => Number.parseFloat(document.querySelector<HTMLElement>(`.p6-bar-${name}`)!.style.width);
  expect(widths('agree')).toBeCloseTo(6500 / 105, 3);
  expect(widths('disagree')).toBeCloseTo(2500 / 105, 3);
  expect(widths('pass')).toBeCloseTo(1500 / 105, 3);
  // Segments left to right: agree, pass, disagree.
  expect([...document.querySelector('.p6-vote-bar')!.children].map((node) => node.className))
    .toEqual(['p6-bar-agree', 'p6-bar-pass', 'p6-bar-disagree']);
  // No whole percent anywhere in the panel.
  expect(document.querySelector('.results-section')?.textContent).not.toMatch(/63|13%|25%/);
});

test('when every statement is still below the floor, the panel says so instead of "no results"', async () => {
  const withheld = {counts: null, percentages: null, belowFloor: true};
  serveResults([{...statement(1, null), informed: withheld}, {...statement(2, null), informed: withheld}]);
  renderPanel();

  expect(await screen.findByText('fewer than 10 responses')).toBeVisible();
  expect(screen.queryByText('No informed-vote results are available yet.')).toBeNull();
  expect(document.querySelector('.p6-vote-bar')).toBeNull();
});

test('the support line is on the preliminary results, with own answers only when the server sent them', async () => {
  serveResults([{...statement(1, 'agree'), informed: banded(90, 0, 10)}], true);
  renderPanel();
  await screen.findAllByText('Statement 1');

  expect(document.querySelector('.lens-support .lens-mark--agree')).not.toBeNull();
});

test('the support line marks no own answer when the server sent none', async () => {
  serveResults([{...statement(1, null), informed: banded(90, 0, 10)}]);
  renderPanel();
  await screen.findAllByText('Statement 1');

  expect(document.querySelector('.lens-support .lens-mark--plain')).not.toBeNull();
  expect(document.querySelector('.lens-legend')).toBeNull();
});

test('under qqx, the preliminary list states its 70% rule, not the final report\'s two thirds (#699)', async () => {
  // Before the final report the server lists at 70%, a band edge (owner, 2026-12-18).
  renderAsQqx();
  serveResults([{...statement(1, null), informed: banded(85, 5, 10), clearMajority: {round: 'informed', side: 'for'}}]);
  renderPanel('qqx');
  await screen.findByRole('heading', {name: '(report-clear-majority)'});

  expect(screen.getByText('(report-clear-majority-rule-banded: 70%)')).toBeVisible();
  expect(screen.queryByText('(report-clear-majority-rule)')).not.toBeInTheDocument();
});

test('the preliminary response minimum stays visible and printing opens the rule for percentage ranges', async () => {
  renderAsQqx();
  serveResults([statement(1, null)]);
  renderPanel('qqx');
  expect(await screen.findByText(/report-response-floor: 10/)).toBeVisible();
  expect(screen.getByText('(report-most-divisive)')).toBeVisible();
  const bands = screen.getByText('(conv-preliminary-methodology)');
  expect(bands).not.toBeVisible();
  const browser = globalThis as unknown as Window;
  fireEvent(browser, new Event('beforeprint'));
  expect(bands).toBeVisible();
  fireEvent(browser, new Event('afterprint'));
  expect(bands).not.toBeVisible();
  fireEvent.click(screen.getByText('(report-methodology-heading)'));
  expect(bands).toBeVisible();
});
