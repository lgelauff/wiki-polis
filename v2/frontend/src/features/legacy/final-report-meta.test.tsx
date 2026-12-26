import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage} from './final-report-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';

type Report = components['schemas']['ResultsReport'];
type Cell = components['schemas']['ResultsGroupCell'];

const META = 'I would stand as a candidate.';

const base: Report = {
  slug: 'community-strategy',
  title: 'Community strategy',
  publication: 'final',
  resultsAvailable: false,
  openedAt: '2026-05-01T12:00:00Z',
  closedAt: '2026-07-01T12:00:00Z',
  phases: [],
  context: {phase: 'report', status: 'final', method: 'report'},
  participation: {initialRound: 55, informedRound: null},
  dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 10},
  moderation: {excludedStatements: 0, excludedParticipants: 0},
  statements: [],
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {
    self: '/api/v1/conversations/community-strategy/results',
    conversation: '/c/community-strategy',
    about: '/c/community-strategy/about',
  },
};

const overall: Report['metaStatements'] = [{
  statement: META,
  tally: {counts: {agree: 17, pass: 8, disagree: 30, voters: 55}, percentages: {agree: 31, pass: 15, disagree: 55}, belowFloor: false},
}];

const exact = (count: number, percentage: number): Cell => ({display: 'exact', count, percentage});
const small: Cell = {display: 'small', count: null, percentage: null};
const withheld: Cell = {display: 'withheld', count: null, percentage: null};

/** Messages come back as their keys (qqx), so no assertion here depends on wording. */
function renderReport(report: Report) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale="qqx"><FinalReportLegacyPage report={report} /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('a report without meta statements has neither section', async () => {
  renderReport(base);
  expect(await screen.findByRole('heading', {name: '(report-howto-heading)'}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByRole('heading', {name: '(report-meta-heading)'})).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', {name: '(report-meta-by-group-heading)'})).not.toBeInTheDocument();
});

test('the overall answers are shown without the per-group section when the server sends only those', async () => {
  renderReport({...base, metaStatements: overall});
  expect(await screen.findByRole('heading', {name: '(report-meta-heading)'}, {timeout: 5000})).toBeVisible();
  expect(screen.getByText('(report-meta-excluded: 1)')).toBeVisible();
  expect(screen.getByText(META)).toBeVisible();
  expect(screen.queryByRole('heading', {name: '(report-meta-by-group-heading)'})).not.toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

test('the per-group table has headers, and hidden counts are shown as text', async () => {
  renderReport({...base, metaStatements: overall, metaStatementsByGroup: {
    status: 'shown',
    smallCountLimit: 5,
    statements: [
      {statement: META, status: 'shown', groups: [
        {agree: withheld, disagree: exact(10, 50), pass: small},
        {agree: withheld, disagree: exact(20, 57), pass: withheld},
      ]},
      {statement: 'I have edited for more than ten years.', status: 'withheld', groups: []},
    ],
  }});
  expect(await screen.findByRole('heading', {name: '(report-meta-by-group-heading)'}, {timeout: 5000})).toBeVisible();
  expect(screen.getByText('(report-meta-by-group-intro)')).toBeVisible();
  expect(screen.getByText('(report-meta-privacy-rule: (results-count-under: 5))')).not.toBeVisible();
  const table = screen.getByRole('table', {name: META});
  expect(table).toBeVisible();
  expect(within(table).getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
    '(conv-vote-agree)', '(report-col-no-opinion)', '(conv-vote-disagree)',
  ]);
  const [first, second] = within(table).getAllByRole('row').slice(1);
  expect(within(first!).getByRole('rowheader')).toHaveTextContent('(report-meta-group-label: 1)');
  expect(within(first!).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
    '(report-meta-cell-withheld)', '(results-count-under: 5)', '(report-meta-cell-count: 10, 50%)',
  ]);
  expect(within(second!).getByRole('rowheader')).toHaveTextContent('(report-meta-group-label: 2)');
  // The second statement has no table, only the line that says so.
  expect(screen.getAllByRole('table')).toHaveLength(1);
  expect(screen.getByText('(report-meta-by-group-withheld)')).toBeVisible();
});

test('before the final report a shown cell is a band without a count', async () => {
  const band = (lower: number): Cell => ({display: 'exact', count: null, percentage: {lower, upper: lower + 10}});
  renderReport({...base, metaStatements: overall, metaStatementsByGroup: {
    status: 'shown',
    smallCountLimit: 5,
    statements: [{statement: META, status: 'shown', groups: [
      {agree: withheld, disagree: band(50), pass: small},
      {agree: withheld, disagree: band(50), pass: withheld},
    ]}],
  }});
  const table = await screen.findByRole('table', {name: META}, {timeout: 5000});
  const [first] = within(table).getAllByRole('row').slice(1);
  expect(within(first!).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
    '(report-meta-cell-withheld)', '(results-count-under: 5)', '(results-percent-band: 50%, 60%)',
  ]);
});

test('a withheld block is one line, without a table', async () => {
  renderReport({...base, metaStatements: overall, metaStatementsByGroup: {
    status: 'withheld', smallCountLimit: 5, statements: [],
  }});
  expect(await screen.findByText('(report-meta-by-group-withheld)', {}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByText('(report-meta-by-group-intro)')).not.toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});


test('a corrected meta statement shows the original, the correction and the response note', async () => {
  renderReport({...base, metaStatements: [{...overall[0]!, statement: 'One claim.', originalStatement: 'One cliam.'}]});
  await screen.findByRole('heading', {name: '(report-meta-heading)'}, {timeout: 5000});
  expect(document.querySelector('.report-stmt-text del')).toHaveTextContent('cliam');
  expect(document.querySelector('.report-stmt-text ins')).toHaveTextContent('claim');
  expect(document.querySelector('.report-corrected-note')).toBeVisible();
});
