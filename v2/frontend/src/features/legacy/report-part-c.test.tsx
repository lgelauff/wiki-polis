import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage} from './final-report-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx} from '../../test/i18n';

type Report = components['schemas']['ResultsReport'];
type Statement = Report['statements'][number];
type Table = components['schemas']['AnswerTable'];

/** Arguments, the opinion landscape and their Highlights in the final report (#729), under qqx. */

function tally(agree: number, pass: number, disagree: number) {
  const voters = agree + pass + disagree;
  return {counts: {agree, pass, disagree, voters}, percentages: {agree: Math.round(agree / voters * 100), pass: Math.round(pass / voters * 100), disagree: Math.round(disagree / voters * 100)}, belowFloor: false};
}

function statement(id: number, number: number, informed: ReturnType<typeof tally>, shift: number | null = null, args?: Statement['arguments']): Statement {
  return {
    statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}.`, originalStatement: null, number, initial: tally(10, 5, 5), informed,
    agreementShift: shift, clearMajority: null, ...(args ? {arguments: args} : {}),
    viewerChoice: null, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

function quadrants(counts: number[][]): Table {
  const base = counts.flat().reduce((sum, value) => sum + value, 0);
  return {belowFloor: false, base, percentages: counts.map((row) => row.map((value) => Math.round(value / base * 100))), counts};
}

const grid: Table = {belowFloor: false, base: 30, percentages: [[10, 10, 10], [10, 10, 10], [10, 10, 20]], counts: [[3, 3, 3], [3, 3, 3], [3, 3, 6]]};
const few: Table = {belowFloor: true, base: null, percentages: null, counts: null};

const args = (pro: number, con: number) => ({
  for: Array.from({length: pro}, (_, index) => `For ${index + 1}.`),
  against: Array.from({length: con}, (_, index) => `Against ${index + 1}.`),
});

// #4 (id 2) and #9 (id 3) split most evenly; id 1 does not split. Agreement rose on id 1 only.
const statements = [
  statement(1, 7, tally(16, 2, 2), 12, args(5, 1)),
  statement(2, 4, tally(8, 4, 8)),
  statement(3, 9, tally(9, 2, 9), 30, args(2, 0)),
];

const base: Report = {
  slug: 'partc', title: 'Part c', publication: 'final', resultsAvailable: true,
  openedAt: '2026-05-01T12:00:00Z', closedAt: '2026-07-01T12:00:00Z',
  phases: [
    {key: 'submission', state: 'ended', startedAt: '2026-05-02T09:00:00Z', endedAt: '2026-05-20T09:00:00Z'},
    {key: 'argument_mapping', state: 'ended', startedAt: '2026-05-20T09:00:00Z', endedAt: '2026-06-01T09:00:00Z'},
    {key: 'informed_voting', state: 'ended', startedAt: '2026-06-01T09:00:00Z', endedAt: '2026-06-10T09:00:00Z'},
  ],
  context: {phase: 'x', status: 'final', method: 'x'},
  participation: {initialRound: 40, informedRound: 30, matchedRounds: 30},
  dataAvailability: {detailedCounts: true, opinionGroups: true, personalLens: false, responseFloor: 10},
  moderation: {excludedStatements: 0, excludedParticipants: 0},
  statements,
  answerPairs: {
    // The server would open on 1 and 2; the landscape opens on the two most divisive, 3 and 2.
    default: {a: 1, b: 2},
    pairs: [
      {a: 1, b: 2, grid, quadrants: quadrants([[10, 5], [5, 10]])},
      {a: 1, b: 3, grid, quadrants: few},
      {a: 2, b: 3, grid, quadrants: quadrants([[12, 3], [0, 15]])},
    ],
  },
  opinionGroups: [
    {label: 'Group 1', memberCount: 13, positions: [{choice: 'agree', statement: 'Statement 1.', percentage: 85}]},
    {label: 'Group 2', memberCount: 12, positions: [{choice: 'disagree', statement: 'Statement 3.', percentage: 70}]},
  ],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api', conversation: '/c/partc', about: '/c/partc/about'},
};

function renderReport(report: Report = base) {
  renderAsQqx();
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

async function sectionOf(key: string) {
  const heading = await screen.findByRole('heading', {name: new RegExp(`^\\(${key}\\)`), level: 2}, {timeout: 5000});
  return heading.closest('section')!;
}

test('arguments: statements by number, three per side open and the rest behind more', async () => {
  renderReport();
  const part = await sectionOf('report-argmap-heading');

  expect([...part.querySelectorAll('.report-stmt-row .report-num')].map((pill) => pill.textContent)).toEqual(['(report-statement-number: 8)', '(report-statement-number: 10)']);
  const forSide = part.querySelector('.p6-args-side--pro')!;
  expect([...forSide.querySelectorAll(':scope > .p6-arg-item')].map((item) => item.textContent)).toEqual(['For 1.', 'For 2.', 'For 3.']);
  const more = forSide.querySelector('details.report-more')!;
  expect(more.querySelector('summary')).toHaveTextContent('(report-hl-more: 2)');
  expect([...more.querySelectorAll('.p6-arg-item')].map((item) => item.textContent)).toEqual(['For 4.', 'For 5.']);
  expect(part.querySelectorAll('.p6-args-side--con details')).toHaveLength(0);
  expect(within(part).getByText('(report-arguments-intro)')).toBeInTheDocument();
});

test('a published report without arguments leaves the section and its contents link out', async () => {
  renderReport({...base, statements: base.statements.map(({arguments: _omitted, ...rest}) => rest)});
  await sectionOf('report-responses-heading');

  expect(screen.queryByRole('heading', {name: /^\(report-argmap-heading\)/})).toBeNull();
  expect(screen.queryByRole('link', {name: '(report-argmap-heading)'})).toBeNull();
});

test('the contents link to arguments and the landscape, in page order', async () => {
  renderReport();
  const nav = await screen.findByRole('navigation', {name: '(report-contents-heading)'}, {timeout: 5000});
  const targets = within(nav).getAllByRole('link').map((link) => link.getAttribute('href'));

  expect(targets).toEqual(['#report-highlights', '#report-responses', '#report-arguments', '#report-landscape', '#report-how-to-read']);
  for (const target of targets) expect(document.querySelector(target!)).not.toBeNull();
});

test('the landscape opens on the two most divisive statements, agree and disagree only, small boxes as fewer than 5', async () => {
  renderReport();
  const part = await sectionOf('report-landscape-heading');

  const selects = within(part).getAllByRole('combobox') as HTMLSelectElement[];
  // Both split evenly; the tie goes by statement number: #4 (id 2) in the rows, #9 (id 3) in the columns.
  expect(selects.map((select) => select.value)).toEqual(['2', '3']);
  expect(within(part).queryByRole('checkbox')).toBeNull();
  const cells = [...part.querySelectorAll('td.lens-cell')] as HTMLElement[];
  expect(cells).toHaveLength(4);
  expect(cells.every((cell) => cell.classList.contains('lens-cell--shaded'))).toBe(true);
  // 3 people agree with #4 and disagree with #9: fewer than 5, without a share or a shade.
  expect(cells.map((cell) => cell.textContent!.includes('(results-count-under: 5)'))).toEqual([false, true, false, false]);
  expect(cells[1]!.style.getPropertyValue('--share')).toBe('');
  expect(cells[0]!.style.getPropertyValue('--share')).toBe('40');
  expect(cells[0]).toHaveTextContent('(conv-participant-count: 12)');
});

test('opinion groups sit in the landscape, marked experimental', async () => {
  renderReport();
  const part = await sectionOf('report-landscape-heading');
  const heading = within(part).getByRole('heading', {name: /\(report-groups-heading\)/, level: 3});

  expect(heading).toHaveAttribute('id', 'report-groups');
  expect(heading).toHaveTextContent('(report-groups-experimental)');
  expect(within(part).getByText('(report-groups-experimental-note)')).toBeInTheDocument();
});

test('Highlights: statements whose agreement rose by 10 points or more, largest first, and the opinion groups', async () => {
  const rise = (id: number, number: number, before: ReturnType<typeof tally>, after: ReturnType<typeof tally>, shift: number | null = null) =>
    ({...statement(id, number, after, shift), initial: before});
  // With the section about people who answered in both rounds on the page, too.
  const answerChanges = [{featuredStatementId: 1, belowFloor: false, counts: [[10, 0, 0], [0, 5, 0], [5, 0, 10]]}];
  renderReport({...base, answerChanges, statements: [
    rise(1, 7, tally(50, 0, 50), tally(60, 0, 40)),
    rise(2, 4, tally(50, 0, 50), tally(59, 0, 41), 20),  // 9 points: left out, whatever the tested shift says
    rise(3, 9, tally(30, 0, 70), tally(65, 0, 35)),
    rise(4, 2, tally(80, 0, 20), tally(50, 0, 50)),
    {...rise(5, 1, tally(10, 0, 90), tally(90, 0, 10)), initial: {counts: null, percentages: null, belowFloor: true}},
  ]});
  const part = await sectionOf('report-hl-heading');
  const items = [...part.querySelectorAll('.report-hl-list > li')];

  const risen = items.find((item) => item.textContent!.includes('(report-hl-risen: 2, 10)'))!;
  expect([...risen.querySelectorAll('tbody th .report-num')].map((pill) => pill.textContent)).toEqual(['(report-statement-number: 10)', '(report-statement-number: 8)']);
  // It compares everyone in each round, as the statement cards do.
  expect(within(risen as HTMLElement).getByRole('link', {name: /\(report-hl-details\)/})).toHaveAttribute('href', '#report-responses');
  const groups = items.find((item) => item.textContent!.includes('(report-hl-groups: 2,'))!;
  expect(groups).toHaveTextContent('(report-groups-experimental)');
  expect(within(groups as HTMLElement).getByRole('link', {name: /\(report-hl-details\)/})).toHaveAttribute('href', '#report-groups');
  expect([...groups.querySelectorAll('tbody tr')].map((row) => row.querySelector('th')!.textContent)).toEqual([
    'Statement 1. ((report-group-label: 1))', 'Statement 3. ((report-group-label: 2))',
  ]);
});

test('Highlights: the rest of a long list of rises is in the statement cards', async () => {
  const answerChanges = [{featuredStatementId: 1, belowFloor: false, counts: [[10, 0, 0], [0, 5, 0], [5, 0, 10]]}];
  renderReport({...base, answerChanges, statements: [1, 2, 3, 4].map((id) => ({...statement(id, id, tally(80, 0, 20)), initial: tally(20, 0, 80)}))});
  const part = await sectionOf('report-hl-heading');
  const risen = [...part.querySelectorAll<HTMLElement>('.report-hl-list > li')].find((item) => item.textContent!.includes('(report-hl-risen: 4, 10)'))!;
  expect(within(risen).getByRole('link', {name: '(report-hl-more: 1)'})).toHaveAttribute('href', '#report-responses');
});

test('Highlights in a preview, where percentages are ranges, leave out the rise in agreement', async () => {
  const band = (lower: number) => ({lower, upper: lower + 10});
  const banded = (agree: number) => ({counts: null, belowFloor: false, percentages: {agree: band(agree), pass: band(0), disagree: band(50)}});
  renderReport({...base, publication: 'preview', statements: base.statements.map((each) => ({...each, initial: banded(30), informed: banded(40)}))});
  const part = await sectionOf('report-hl-heading');

  expect(part.textContent).not.toContain('(report-hl-risen');
});

test('Highlights say so when agreement rose by 10 points on no statement, and leave groups out without them', async () => {
  renderReport({...base, opinionGroups: [], statements: base.statements.map((each) => ({...each, informed: each.initial}))});
  const part = await sectionOf('report-hl-heading');

  expect(within(part).getByText('(report-hl-risen-none: 10)')).toBeInTheDocument();
  expect(part.textContent).not.toContain('(report-hl-groups');
});

test('with minimums lowered on staging a small box in the landscape shows its count (#741)', async () => {
  const lowerMinimums = {responses: 3, groupMembers: 3, smallCount: 1, intermediateParticipants: 3, ownResponses: 3};
  renderReport({...base, dataAvailability: {...base.dataAvailability, lowerMinimums}});
  const part = await sectionOf('report-landscape-heading');

  const cells = [...part.querySelectorAll('td.lens-cell')] as HTMLElement[];
  expect(cells.some((cell) => cell.textContent!.includes('results-count-under'))).toBe(false);
  expect(cells[1]).toHaveTextContent('(conv-participant-count: 3)');
});
