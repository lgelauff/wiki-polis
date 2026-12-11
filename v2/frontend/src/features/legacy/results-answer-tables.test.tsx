import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {ResultsAnswerChanges, ResultsAnswerPairs} from './results-answer-tables';

type Report = components['schemas']['ResultsReport'];
type Statement = components['schemas']['ResultsStatement'];
type Table = components['schemas']['AnswerTable'];

function statement(id: number, viewerChoice: Statement['viewerChoice'] = null): Statement {
  return {
    featuredStatementId: id, statement: `Statement ${id}`, initial: null,
    informed: {counts: null, percentages: {agree: 50, pass: 10, disagree: 40}, belowFloor: false},
    agreementShift: null, viewerChoice, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

const table = (percentages: number[][], counts: number[][] | null, base: Table['base']): Table =>
  ({belowFloor: false, fewPerAnswer: false, base, percentages, counts});
const withheld: Table = {belowFloor: true, fewPerAnswer: false, base: null, percentages: null, counts: null};
const fewPerAnswer: Table = {belowFloor: false, fewPerAnswer: true, base: null, percentages: null, counts: null};

function report(overrides: Partial<Report>, personalLens = false): Report {
  return {
    slug: 'community-strategy', title: 'Community strategy', publication: 'final', resultsAvailable: true,
    openedAt: '2026-05-01T12:00:00Z', closedAt: '2026-06-01T12:00:00Z', phases: [],
    context: {phase: 'Publish', status: 'final', method: 'Method.'},
    participation: {initialRound: 30, informedRound: 30},
    dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens, responseFloor: 10},
    moderation: {excludedStatements: 0, excludedParticipants: 0},
    statements: [], opinionGroups: [],
    viewer: {participating: personalLens, pseudonym: null, revealState: null},
    links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
    ...overrides,
  };
}

/** Rendered under qqx, so the page shows message keys and no test depends on wording. */
function renderView(view: React.ReactNode) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}><MessageProvider locale="qqx">{view}</MessageProvider></Suspense>
    </QueryClientProvider>,
  );
}

/** Rows of the body as text per cell, without the header cells. */
function cells(grid: HTMLElement) {
  return within(grid).getAllByRole('row').slice(2).map((row) =>
    within(row).getAllByRole('cell').map((cell) => cell.textContent));
}

const PAIRS: NonNullable<Report['answerPairs']> = {
  default: {a: 2, b: 3},
  pairs: [
    {a: 1, b: 2, grid: table([[30, 0, 30], [0, 0, 0], [20, 0, 20]], null, {lower: 25, upper: 29}), quadrants: table([[30, 30], [20, 20]], null, {lower: 25, upper: 29})},
    {a: 1, b: 3, grid: withheld, quadrants: withheld},
    {a: 2, b: 3,
      grid: table([[40, 0, 20], [4, 0, 4], [32, 0, 0]], [[10, 0, 5], [1, 0, 1], [8, 0, 0]], 25),
      quadrants: table([[43, 22], [35, 0]], [[10, 5], [8, 0]], 23)},
  ],
};

test('nothing is drawn when the server sent no pairs', () => {
  const {container} = renderView(<ResultsAnswerPairs report={report({statements: [statement(1), statement(2)]})} headingLevel={2} />);
  expect(container.querySelector('.lens-pairs')).toBeNull();
});

test('the view opens on the pair the server chose, as a labelled two by two table with counts', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2), statement(3)]})} headingLevel={2} />);
  const grid = await screen.findByRole('table', {name: '(results-lens-pairs-heading)'});

  expect(within(grid).getByRole('rowheader', {name: 'Statement 2'})).toBeInTheDocument();
  expect(within(grid).getByRole('columnheader', {name: 'Statement 3'})).toBeInTheDocument();
  expect(within(grid).getAllByRole('columnheader', {name: /conv-vote-/}).map((cell) => cell.textContent))
    .toEqual(['(conv-vote-agree)', '(conv-vote-disagree)']);
  expect(cells(grid)).toEqual([
    ['43%(conv-participant-count: 10)', '22%(conv-participant-count: 5)'],
    ['35%(conv-participant-count: 8)', '0%(conv-participant-count: 0)'],
  ]);
  expect(screen.getByText(/results-lens-pair-base-quadrants: \(conv-participant-count: 23\)/)).toBeInTheDocument();
  expect(grid.querySelector('.lens-cell--own')).toBeNull();
});

test('pass can be included, and either statement swapped, with the keyboard-operable native controls', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2), statement(3)]})} headingLevel={2} />);
  await screen.findByRole('table');

  fireEvent.click(screen.getByRole('checkbox', {name: '(results-lens-pairs-with-pass)'}));
  expect(cells(screen.getByRole('table'))).toHaveLength(3);
  expect(cells(screen.getByRole('table'))[1]).toEqual(['4%(conv-participant-count: 1)', '0%(conv-participant-count: 0)', '4%(conv-participant-count: 1)']);
  expect(screen.getByText(/results-lens-pair-base-grid: \(conv-participant-count: 25\)/)).toBeInTheDocument();

  // Statement 3 into the rows of a pair the server stored the other way round (1, 2 -> 2, 1).
  fireEvent.change(screen.getByRole('combobox', {name: '(results-lens-pairs-columns)'}), {target: {value: '1'}});
  // Rows are now statement 2 and columns statement 1: the stored table is turned.
  expect(cells(screen.getByRole('table'))).toEqual([['30%', '0%', '20%'], ['0%', '0%', '0%'], ['30%', '0%', '20%']]);
  // Before close the base is a range and there are no counts.
  expect(screen.getByText(/results-lens-pair-base-grid: \(results-participant-range: /)).toBeInTheDocument();

  // A pair with too few people shows a notice in place of the table.
  fireEvent.change(screen.getByRole('combobox', {name: '(results-lens-pairs-rows)'}), {target: {value: '3'}});
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByText(/results-tally-few: 10/)).toBeInTheDocument();
});

test('the same statement cannot be chosen on both axes', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2), statement(3)]})} headingLevel={2} />);
  await screen.findByRole('table');
  const rows = screen.getByRole('combobox', {name: '(results-lens-pairs-rows)'});

  expect(within(rows).getByRole('option', {name: 'Statement 3'})).toBeDisabled();
  expect(within(rows).getByRole('option', {name: 'Statement 1'})).toBeEnabled();
});

test('a participant who answered both statements has their own cell marked in text', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2, 'disagree'), statement(3, 'agree')]}, true)} headingLevel={2} />);
  const grid = await screen.findByRole('table');

  const own = grid.querySelectorAll('.lens-cell--own');
  expect(own).toHaveLength(1);
  expect(own[0]).toHaveTextContent('35%');
  expect(own[0]).toHaveTextContent('(results-lens-you)');
  expect(screen.queryByText(/results-lens-pairs-own-unmarked/)).not.toBeInTheDocument();
});

test('a pass is marked only when pass is included; an unanswered statement never', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2, 'pass'), statement(3, 'disagree')]}, true)} headingLevel={2} />);
  const grid = await screen.findByRole('table');
  expect(grid.querySelector('.lens-cell--own')).toBeNull();
  expect(screen.getByText(/results-lens-pairs-own-unmarked/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('checkbox'));
  const own = screen.getByRole('table').querySelectorAll('.lens-cell--own');
  expect(own).toHaveLength(1);
  expect(own[0]).toHaveTextContent('4%(conv-participant-count: 1)(results-lens-you)');

  fireEvent.change(screen.getByRole('combobox', {name: '(results-lens-pairs-columns)'}), {target: {value: '1'}});
  expect(screen.getByRole('table').querySelector('.lens-cell--own')).toBeNull();
});

test('without the personal flag no cell is marked, whatever the rows say', async () => {
  renderView(<ResultsAnswerPairs report={report({answerPairs: PAIRS, statements: [statement(1), statement(2, 'disagree'), statement(3, 'agree')]})} headingLevel={2} />);
  const grid = await screen.findByRole('table');

  expect(grid.querySelector('.lens-cell--own')).toBeNull();
  expect(document.body.textContent).not.toMatch(/results-lens-you|results-lens-pairs-own-unmarked/);
});

// ── Kept or changed ──────────────────────────────────────────────────────────

const CHANGES: NonNullable<Report['answerChanges']> = [
  {featuredStatementId: 1, table: withheld},
  {featuredStatementId: 2, table: table([[60, 0, 36], [0, 0, 0], [0, 0, 4]], [[15, 0, 9], [0, 0, 0], [0, 0, 1]], 25)},
];

function delta(initial: 'agree' | 'pass' | 'disagree', informed: 'agree' | 'pass' | 'disagree') {
  return {initial, informed, changed: initial !== informed};
}

test('no change table is drawn when the server sent none', () => {
  const {container} = renderView(<ResultsAnswerChanges report={report({statements: [statement(1), statement(2)]})} />);
  expect(container.querySelector('.lens-changes')).toBeNull();
});

test('the change table opens on a statement with enough people and says who kept and who changed', async () => {
  renderView(<ResultsAnswerChanges report={report({answerChanges: CHANGES, statements: [statement(1), statement(2)]})} />);
  const grid = await screen.findByRole('table', {name: '(results-lens-changes-heading)'});

  expect(screen.getByRole('combobox', {name: '(report-col-statement)'})).toHaveValue('2');
  expect(within(grid).getByRole('rowheader', {name: '(report-col-initial)'})).toBeInTheDocument();
  expect(within(grid).getByRole('columnheader', {name: '(report-col-informed)'})).toBeInTheDocument();
  expect(within(grid).getAllByRole('columnheader', {name: /conv-vote-/}).map((cell) => cell.textContent))
    .toEqual(['(conv-vote-agree)', '(conv-vote-pass)', '(conv-vote-disagree)']);
  expect(cells(grid)[0]).toEqual(['60%(conv-participant-count: 15)', '0%(conv-participant-count: 0)', '36%(conv-participant-count: 9)']);
  expect(screen.getByText(/results-lens-change-base: \(conv-participant-count: 25\)/)).toBeInTheDocument();
  // 15 + 0 + 1 on the diagonal kept their answer; the other 9 changed it.
  expect(screen.getByText(/results-lens-changes-summary: 16, 9/)).toBeInTheDocument();
  expect(grid.querySelector('.lens-cell--own')).toBeNull();
});

test('a statement with too few people in both rounds shows a notice in place of the table', async () => {
  renderView(<ResultsAnswerChanges report={report({answerChanges: CHANGES, statements: [statement(1), statement(2)]})} />);
  await screen.findByRole('table');

  fireEvent.change(screen.getByRole('combobox'), {target: {value: '1'}});

  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByText(/results-tally-few: 10/)).toBeInTheDocument();
});

test('a participant sees their own cell: the Explore answer in the rows, the informed answer in the columns', async () => {
  renderView(<ResultsAnswerChanges report={report({answerChanges: CHANGES, statements: [statement(1), {...statement(2, 'disagree'), personalDelta: delta('agree', 'disagree')}]}, true)} />);
  const grid = await screen.findByRole('table');

  const own = grid.querySelectorAll('.lens-cell--own');
  expect(own).toHaveLength(1);
  expect(own[0]).toHaveTextContent('36%(conv-participant-count: 9)(results-lens-you)');
});

test('the own cell needs the personal flag and both answers', async () => {
  const {unmount} = renderView(<ResultsAnswerChanges report={report({answerChanges: CHANGES, statements: [statement(1), {...statement(2, 'disagree'), personalDelta: delta('agree', 'disagree')}]})} />);
  expect((await screen.findByRole('table')).querySelector('.lens-cell--own')).toBeNull();
  unmount();

  renderView(<ResultsAnswerChanges report={report({answerChanges: CHANGES, statements: [statement(1), statement(2, 'disagree')]}, true)} />);
  expect((await screen.findByRole('table')).querySelector('.lens-cell--own')).toBeNull();
});

// ── A table withheld because one of its answers has few people ───────────────

test('a pair withheld for a small row or column says so, in both forms, and shows no number', async () => {
  const pairs: NonNullable<Report['answerPairs']> = {
    default: {a: 2, b: 3},
    pairs: [PAIRS.pairs[2]!, {a: 1, b: 2, grid: fewPerAnswer, quadrants: fewPerAnswer}, {a: 1, b: 3, grid: withheld, quadrants: withheld}],
  };
  renderView(<ResultsAnswerPairs report={report({answerPairs: pairs, statements: [statement(1, 'agree'), statement(2, 'agree'), statement(3)]}, true)} headingLevel={2} />);
  await screen.findByRole('table');

  fireEvent.change(screen.getByRole('combobox', {name: '(results-lens-pairs-columns)'}), {target: {value: '1'}});

  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByText('(results-lens-table-withheld)')).toBeInTheDocument();
  expect(screen.queryByText(/results-tally-few|results-lens-you|results-lens-pair-base/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox'));
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByText('(results-lens-table-withheld)')).toBeInTheDocument();
});

test('the change view opens on a statement whose table is shown and says when another is withheld', async () => {
  const changes: NonNullable<Report['answerChanges']> = [{featuredStatementId: 1, table: fewPerAnswer}, CHANGES[1]!];
  renderView(<ResultsAnswerChanges report={report({answerChanges: changes, statements: [statement(1), statement(2)]})} />);
  await screen.findByRole('table');
  expect(screen.getByRole('combobox')).toHaveValue('2');

  fireEvent.change(screen.getByRole('combobox'), {target: {value: '1'}});

  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.getByText('(results-lens-table-withheld)')).toBeInTheDocument();
  expect(screen.queryByText(/results-lens-changes-summary|results-lens-change-base/)).not.toBeInTheDocument();
});
