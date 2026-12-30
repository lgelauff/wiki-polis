import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {reportHtml} from './report-snapshot';
import {FinalReportLegacyPage, publishedArguments} from './final-report-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx} from '../../test/i18n';

type Report = components['schemas']['ResultsReport'];
type Statement = Report['statements'][number];
type Change = NonNullable<Report['answerChanges']>[number];

/** Who changed their response and the shift on cards (#728). Under qqx, so each line is
 *  shown to come from its key. */

const tally = {counts: {agree: 14, pass: 4, disagree: 2, voters: 20}, percentages: {agree: 70, pass: 20, disagree: 10}, belowFloor: false};

function statement(id: number, number: number | null, shift: number | null = null): Statement {
  return {
    statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}.`, originalStatement: null, number, initial: tally, informed: tally,
    agreementShift: shift, clearMajority: {round: 'informed', side: 'for'},
    viewerChoice: null, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

/** A flow as the server sends it: exact counts, or null with too few people in both rounds. */
function flow(featuredStatementId: number, counts: number[][] | null): Change {
  return {featuredStatementId, belowFloor: counts === null, counts};
}

// Rows Explore, columns informed opinion, both agree / no opinion / disagree.
// 12 kept agree, 6 no opinion -> agree, 3 disagree -> agree, 7 kept disagree, 2 kept no opinion.
const MOVED = [[12, 0, 0], [6, 2, 0], [3, 0, 7]];

const base: Report = {
  slug: 'flows', title: 'Flows', publication: 'final', resultsAvailable: true,
  openedAt: '2026-05-01T12:00:00Z', closedAt: '2026-07-01T12:00:00Z',
  phases: [
    {key: 'submission', state: 'ended', startedAt: '2026-05-02T09:00:00Z', endedAt: '2026-05-20T09:00:00Z'},
    // Featured selection ran between the two: a pause before Arguments.
    {key: 'argument_mapping', state: 'ended', startedAt: '2026-05-25T09:00:00Z', endedAt: '2026-06-01T09:00:00Z'},
    {key: 'informed_voting', state: 'ended', startedAt: '2026-06-01T09:00:00Z', endedAt: '2026-06-10T09:00:00Z'},
  ],
  context: {phase: 'x', status: 'final', method: 'x'},
  participation: {initialRound: 40, informedRound: 30, matchedRounds: 30},
  dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 10},
  moderation: {excludedStatements: 1, excludedParticipants: 0},
  statements: [statement(1, 7, 30), statement(2, 3), statement(3, 5, -40), statement(4, 2)],
  answerChanges: [
    flow(1, MOVED),
    flow(2, null),
    flow(3, [[20, 0, 0], [0, 0, 0], [0, 0, 10]]),
    flow(4, [[20, 0, 0], [0, 0, 0], [0, 0, 10]]),
  ],
  contributions: {statements: {published: 38, unpublished: 3}, arguments: 12, responses: {initial: 500, informed: 240}},
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api', conversation: '/c/flows', about: '/c/flows/about'},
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

async function flowCards() {
  await screen.findByRole('heading', {name: /\(report-changed-heading\)/, level: 3}, {timeout: 5000});
  return [...document.querySelectorAll('.report-flow-card')] as HTMLElement[];
}

test('flows: largest shift first, ties by statement number, too few people last', async () => {
  renderReport();
  const cards = await flowCards();
  // |-40| on #5, then |30| on #7, then #2 with no shift, and #3 with too few people last.
  expect(cards.map((card) => card.querySelector('.report-num')?.textContent)).toEqual(['(report-statement-number: 6)', '(report-statement-number: 8)', '(report-statement-number: 3)', '(report-statement-number: 4)']);
});

test('a flow lists moves of 5 or more, "fewer than 5" for the rest, and who kept their response', async () => {
  renderReport();
  const card = (await flowCards()).find((each) => each.querySelector('.report-num')?.textContent === '(report-statement-number: 8)')!;

  // The sums are exact: 6 + 3 changed, of 30.
  expect(within(card).getByText('(report-changed-summary: 9, 30)')).toBeInTheDocument();
  const moves = [...card.querySelectorAll('.report-flow-moves li')].map((item) => item.textContent);
  expect(moves).toEqual([
    '(report-changed-move: (report-legend-no-opinion), (report-badge-agree), 6)',
    '(report-changed-move: (report-badge-disagree), (report-badge-agree), (results-count-under: 5))',
    '(report-changed-kept: 21)',
  ]);
  expect(within(card).getByText('(report-changed-largest: (report-legend-no-opinion), (report-badge-agree))')).toBeInTheDocument();
  // One band per move, in the colour of the response it came from; who kept is not drawn.
  expect([...card.querySelectorAll('.report-flow-band')].map((band) => band.getAttribute('class'))).toEqual([
    'report-flow-band report-flow-band--pass', 'report-flow-band report-flow-band--disagree',
  ]);
  // On hover, too, a move of 1 to 4 reads "fewer than 5".
  expect([...card.querySelectorAll('.report-flow-band title')].map((title) => title.textContent)).toEqual([
    '(report-changed-move: (report-legend-no-opinion), (report-badge-agree), 6)',
    '(report-changed-move: (report-badge-disagree), (report-badge-agree), (results-count-under: 5))',
  ]);
});

/** A band's height in the picture: the path starts at y0 on the left and closes at y0 + band. */
function bandHeight(band: Element) {
  const numbers = band.getAttribute('d')!.match(/-?\d+(\.\d+)?/g)!.map(Number);
  return Math.round((numbers[numbers.length - 1]! - numbers[1]!) * 1000) / 1000;
}

test('a band is drawn at its true width, a move of fewer than 5 included', async () => {
  renderReport();
  const card = (await flowCards()).find((each) => each.querySelector('.report-num')?.textContent === '(report-statement-number: 8)')!;
  // 30 people fill the picture's height of 100: 6 people are 20, 3 people are 10.
  expect([...card.querySelectorAll('.report-flow-band')].map(bandHeight)).toEqual([20, 10]);
});

test('when every move is fewer than 5, the largest is still named and no number is given', async () => {
  renderReport({...base, answerChanges: [flow(1, [[20, 1, 0], [0, 2, 0], [4, 0, 7]]), ...base.answerChanges!.slice(1)]});
  const card = (await flowCards()).find((each) => each.querySelector('.report-num')?.textContent === '(report-statement-number: 8)')!;
  expect(within(card).getByText('(report-changed-largest: (report-badge-disagree), (report-badge-agree))')).toBeInTheDocument();
  expect([...card.querySelectorAll('.report-flow-moves li')].map((item) => item.textContent)).toEqual([
    '(report-changed-move: (report-badge-agree), (report-legend-no-opinion), (results-count-under: 5))',
    '(report-changed-move: (report-badge-disagree), (report-badge-agree), (results-count-under: 5))',
    '(report-changed-kept: 29)',
  ]);
});

test('with too few people in both rounds a flow is grey pills that say so, and nothing else', async () => {
  renderReport();
  const card = (await flowCards()).find((each) => each.querySelector('.report-num')?.textContent === '(report-statement-number: 4)')!;

  expect(card.querySelector('.report-flow-few')).toHaveAttribute('title', '(report-changed-too-few-title: 10)');
  expect(card.querySelector('.report-flow-svg')).toBeNull();
  expect(card.textContent).not.toContain('(report-changed-summary');
});

test('a flow where no one moved says so', async () => {
  renderReport();
  const card = (await flowCards()).find((each) => each.querySelector('.report-num')?.textContent === '(report-statement-number: 3)')!;
  expect(within(card).getByText('(report-changed-none)')).toBeInTheDocument();
  expect(card.querySelectorAll('.report-flow-band')).toHaveLength(0);
});

test('a reader who joined sees their own two responses under the flow', async () => {
  renderReport({
    ...base,
    dataAvailability: {...base.dataAvailability, personalLens: true},
    statements: base.statements.map((each) => each.featuredStatementId === 1
      ? {...each, personalDelta: {initial: 'disagree', informed: 'agree', changed: true}} : each),
  });
  const cards = await flowCards();
  expect(cards.flatMap((card) => [...card.querySelectorAll('.report-flow-you')].map((line) => line.textContent)))
    .toEqual(['(report-changed-you: (report-badge-disagree), (report-badge-agree))']);
  const bands = document.querySelectorAll('.report-flow-band--own');
  expect(bands).toHaveLength(1);
  expect(bands[0]).toHaveClass('report-flow-band--disagree');
});

test('without the change counts there is no flow section', async () => {
  const {answerChanges: _omitted, ...withoutChanges} = base;
  renderReport(withoutChanges);
  await screen.findByRole('heading', {name: /\(report-responses-heading\)/}, {timeout: 5000});
  expect(screen.queryByRole('heading', {name: /\(report-changed-heading\)/, level: 3})).toBeNull();
});

test('a statement card shows its number and, only where the server sent one, its shift', async () => {
  renderReport();
  await flowCards();
  const card = (number: string) => [...document.querySelectorAll('.report-card:not(.report-flow-card)')]
    .find((each) => each.querySelector('.report-num')?.textContent === number)!;

  expect(card('(report-statement-number: 8)').querySelector('.report-card-shift')).toHaveAttribute('title', '(report-card-shift-up: 30)');
  expect(card('(report-statement-number: 8)').querySelector('.report-card-shift [aria-hidden]')).toHaveTextContent('+30');
  expect(card('(report-statement-number: 6)').querySelector('.report-card-shift')).toHaveAttribute('title', '(report-card-shift-down: 40)');
  expect(card('(report-statement-number: 3)').querySelector('.report-card-shift')).toBeNull();
});

test('a change of less than 10 points shows as small text, never as a number; 10 points shows the number', async () => {
  const shifts = [9, -9, 0, 10, -10, null];
  renderReport({...base, answerChanges: undefined, statements: shifts.map((shift, index) =>
    ({...base.statements[0]!, statementId: 200 + index, featuredStatementId: 20 + index, number: 30 + index, agreementShift: shift}))} as unknown as Report);
  await screen.findByRole('heading', {name: /\(report-responses-heading\)/}, {timeout: 5000});
  const cards = [...document.querySelectorAll('.report-card')];
  const shown = shifts.map((_, index) => cards.find((each) => each.querySelector('.report-num')?.textContent === `(report-statement-number: ${31 + index})`)!
    .querySelector('.report-card-shift'));

  for (const small of shown.slice(0, 3)) {
    expect(small).toHaveTextContent('(report-card-shift-small: <10)');
    expect(small).toHaveClass('report-card-shift--small');
  }
  expect(shown[3]).toHaveAttribute('title', '(report-card-shift-up: 10)');
  expect(shown[4]).toHaveAttribute('title', '(report-card-shift-down: 10)');
  expect(shown[5]).toBeNull();
});

test('the private HTML marks only submitted numbers, the matching shares and an unambiguous argument', async () => {
  const personal: Report = {
    ...base,
    viewer: {...base.viewer, participating: true},
    dataAvailability: {...base.dataAvailability, personalLens: true},
    statements: base.statements.map((each) => each.featuredStatementId === 1 ? {
      ...each, viewerSubmitted: true, viewerChoice: 'agree',
      personalDelta: {initial: 'pass', informed: 'agree', changed: true},
      arguments: {for: ['Other', 'Two', 'Three', 'Beyond the first three'], against: ['Against']},
      viewerArguments: {for: 3},
    } : each),
  };
  renderReport(personal);
  await flowCards();
  const report = document.querySelector<HTMLElement>('.report-page')!;
  const number = report.querySelector('.report-num mark')!;
  expect(number).toHaveTextContent('(report-own-statement)');
  expect(number).toHaveTextContent('(report-statement-number: 8)');
  expect(number).not.toHaveTextContent('Statement 1.');
  const shares = [...report.querySelectorAll('[aria-labelledby="report-responses"] .p6-bar-label mark')];
  expect(shares).toHaveLength(2);
  expect(shares[0]).toHaveTextContent('20%');
  expect(shares[1]).toHaveTextContent('70%');
  const rank = report.querySelector('.p6-arg-item mark')!;
  expect(rank).toHaveTextContent('(report-own-argument) 4');
  expect(rank.parentElement).toHaveTextContent('Beyond the first three');
  expect(rank).not.toHaveTextContent('Beyond the first three');
  expect(report).toHaveTextContent('(report-own-note)');
  const copy = reportHtml(report, {title: 'The report', note: 'Source'});
  expect(copy).toContain('(report-own-argument)');
  expect(copy).toContain('report-flow-band--own');
  expect(copy).toContain('(report-own-statement)');
  expect(publishedArguments(personal)).toEqual([{
    statement: 'Statement 1.', for: ['Other', 'Two', 'Three', 'Beyond the first three'], against: ['Against'],
  }]);
});

test('withheld figures cannot be marked, and a kept response draws no movement', async () => {
  renderReport({
    ...base, dataAvailability: {...base.dataAvailability, personalLens: true},
    statements: base.statements.map((row) => row.featuredStatementId === 2 ? {
      ...row, initial: {counts: null, percentages: null, belowFloor: true},
      personalDelta: {initial: 'agree', informed: 'pass', changed: true},
    } : row.featuredStatementId === 3 ? {
      ...row, personalDelta: {initial: 'agree', informed: 'agree', changed: false},
    } : row),
  });
  await flowCards();
  expect(screen.getByText('(report-kept-you: (report-badge-agree))')).toBeVisible();
  expect(document.querySelector('.report-flow-band--own')).toBeNull();
  expect(document.querySelector('.p6-bar-label.muted mark')).toBeNull();
  expect(screen.queryByText(/report-changed-you/)).toBeNull();
});
