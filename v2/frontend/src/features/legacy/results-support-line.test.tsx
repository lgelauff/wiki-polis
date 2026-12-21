import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {MARK_WIDTH, ResultsSupportLine, stackMarks} from './results-support-line';

type Statement = components['schemas']['ResultsStatement'];

function statement(id: number, agree: number, viewerChoice: Statement['viewerChoice'] = null, voters: number | null = 20): Statement {
  return {
    statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}`, originalStatement: null, initial: null,
    informed: {
      counts: voters === null ? null : {agree: 0, pass: 0, disagree: 0, voters},
      percentages: {agree, pass: 10, disagree: 90 - agree}, belowFloor: false,
    },
    number: null, agreementShift: null, clearMajority: null, viewerChoice, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

const withheld: Statement = {
  ...statement(9, 0), informed: {counts: null, percentages: null, belowFloor: true},
};

/** Rendered under qqx, so the page shows message keys and no test depends on wording. */
function renderLine(statements: Statement[], personal: boolean) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale="qqx">
          <ResultsSupportLine statements={statements} personal={personal} floor={10} headingLevel={2} />
        </MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
}

async function marks() {
  // <details> is a group too, so the line is found by its accessible name.
  const line = await screen.findByRole('group', {name: '(results-lens-support-heading)'});
  return within(line).getAllByRole('button');
}

test('marks with the same or nearly the same support never share a level', () => {
  const levels = stackMarks([
    {id: 1, support: 40}, {id: 2, support: 40}, {id: 3, support: 40 + MARK_WIDTH - 1},
    {id: 4, support: 40 + MARK_WIDTH}, {id: 5, support: 90},
  ]);
  const placed = [...levels].map(([id, level]) => ({id, level, support: [0, 40, 40, 40 + MARK_WIDTH - 1, 40 + MARK_WIDTH, 90][id]!}));
  for (const left of placed) for (const right of placed) {
    if (left.id < right.id && left.level === right.level) {
      expect(Math.abs(left.support - right.support)).toBeGreaterThanOrEqual(MARK_WIDTH);
    }
  }
  expect(new Set([levels.get(1), levels.get(2), levels.get(3)]).size).toBe(3);
  expect(levels.get(5)).toBe(0);
});

test('every statement with figures is a mark at its support; a withheld one is left off and counted', async () => {
  renderLine([statement(1, 70), statement(2, 70), statement(3, 15), withheld], false);

  const buttons = await marks();
  expect(buttons).toHaveLength(3);
  expect(buttons.map((button) => button.style.insetInlineStart).sort()).toEqual(['15%', '70%', '70%']);
  const [first, second] = buttons.filter((button) => button.style.insetInlineStart === '70%');
  expect(first!.style.bottom).not.toBe(second!.style.bottom);
  expect(screen.getByText(/results-lens-withheld: 1, 10/)).toBeInTheDocument();
});

test('a mark carries its number of responses when the report gives counts, and none otherwise', async () => {
  const {unmount} = renderLine([statement(1, 70, null, 37)], false);
  expect(within((await marks())[0]!).getByText('37')).toBeInTheDocument();
  expect(screen.getByText(/results-lens-count-note/)).toBeInTheDocument();
  unmount();

  renderLine([statement(1, 70, null, null)], false);
  expect((await marks())[0]!.querySelector('.lens-mark-dot')).toBeEmptyDOMElement();
  expect(screen.queryByText(/results-lens-count-note/)).not.toBeInTheDocument();
});

test('selecting a mark with the keyboard shows the statement, its three shares and its responses', async () => {
  renderLine([statement(1, 70, null, 37), statement(2, 20)], false);
  const mark = (await marks()).filter((button) => button.style.insetInlineStart === '70%')[0]!;
  expect(mark).toHaveAttribute('aria-pressed', 'false');

  // A native button: Enter and Space activate it, and it is in the tab order.
  mark.focus();
  expect(mark).toHaveFocus();
  fireEvent.click(mark);

  expect(mark).toHaveAttribute('aria-pressed', 'true');
  const detail = document.querySelector<HTMLElement>('.lens-detail')!;
  expect(detail).toHaveAttribute('aria-live', 'polite');
  expect(within(detail).getByText(/conv-results-quoted: Statement 1/)).toBeInTheDocument();
  expect(within(detail).getByText(/report-bar-title: 70%, 20%, 10%/)).toBeInTheDocument();
  expect(within(detail).getByText(/results-lens-responses: 37/)).toBeInTheDocument();
  expect(within(detail).queryByText(/conv-vote-you-voted/)).not.toBeInTheDocument();
});

test('for a participant each mark says their own answer in text as well as by class', async () => {
  renderLine([statement(1, 70, 'agree'), statement(2, 50, 'disagree'), statement(3, 30, 'pass'), statement(4, 10, null)], true);
  const byId = new Map((await marks()).map((button) => [within(button).getByText(/^Statement \d$/).textContent, button]));

  expect(byId.get('Statement 1')).toHaveClass('lens-mark--agree');
  expect(within(byId.get('Statement 1')!).getByText('(conv-p6-voted-agree)')).toBeInTheDocument();
  expect(byId.get('Statement 2')).toHaveClass('lens-mark--disagree');
  expect(within(byId.get('Statement 2')!).getByText('(conv-p6-voted-disagree)')).toBeInTheDocument();
  expect(byId.get('Statement 3')).toHaveClass('lens-mark--pass');
  expect(within(byId.get('Statement 3')!).getByText('(report-col-no-opinion)')).toBeInTheDocument();
  expect(byId.get('Statement 4')).toHaveClass('lens-mark--none');
  expect(within(byId.get('Statement 4')!).getByText('(results-lens-not-answered)')).toBeInTheDocument();
  expect(screen.getByText(/results-lens-own-legend/)).toBeInTheDocument();

  fireEvent.click(byId.get('Statement 2')!);
  expect(within(document.querySelector<HTMLElement>('.lens-detail')!).getByText(/conv-vote-you-voted: \(conv-vote-disagree\)/)).toBeInTheDocument();
});

test('without own answers no mark, legend or column says anything about the reader', async () => {
  // The server sent a choice by mistake: without the personal flag the page ignores it.
  renderLine([statement(1, 70, 'agree')], false);
  const [mark] = await marks();

  expect(mark).toHaveClass('lens-mark--plain');
  expect(document.body.textContent).not.toMatch(/conv-p6-voted|results-lens-not-answered|results-lens-own-legend|results-lens-col-yours/);
});

test('the table says the same as the line: one row per statement, with the own answer as text', async () => {
  renderLine([statement(1, 70, 'agree', 37), statement(2, 20, null, 12)], true);
  await marks();
  const table = document.querySelector<HTMLTableElement>('.lens-table')!;
  const rows = within(table).getAllByRole('row', {hidden: true}).slice(1);

  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('Statement 1');
  expect(rows[0]).toHaveTextContent('70%');
  expect(rows[0]).toHaveTextContent('37');
  expect(rows[0]).toHaveTextContent('(conv-p6-voted-agree)');
  expect(rows[1]).toHaveTextContent('(results-lens-not-answered)');
});

test('before the final report a mark sits at its band middle, the lowest band at 0, and no exact share or count is shown', async () => {
  const banded = (id: number, lower: number): Statement => ({
    ...statement(id, 0),
    informed: {
      // A site admin's preview: bands, and the number of responses as a range.
      counts: {agree: null, pass: null, disagree: null, voters: {lower: 20, upper: 24}},
      percentages: {agree: {lower, upper: lower + 10}, pass: {lower: 0, upper: 10}, disagree: {lower: 0, upper: 10}},
      belowFloor: false,
    },
  });
  renderLine([banded(1, 60), banded(2, 0)], false);

  const buttons = await marks();
  expect(buttons.map((button) => button.style.insetInlineStart).sort()).toEqual(['0%', '65%']);
  // A range is not a number to put in a mark.
  for (const button of buttons) expect(button.querySelector('.lens-mark-dot')).toBeEmptyDOMElement();
  fireEvent.click(buttons.find((button) => button.style.insetInlineStart === '65%')!);
  const detail = document.querySelector<HTMLElement>('.lens-detail')!;
  expect(within(detail).getByText(/report-bar-title: \(results-percent-band: 60%, 70%\)/)).toBeInTheDocument();
  expect(within(detail).getByText(/results-lens-responses-range: \(results-count-range: 20, 24\)/)).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/65%/);
});

test('a pass is "no opinion" on the support line: the report keys, not the voting ones', async () => {
  renderLine([statement(1, 70, 'agree'), statement(3, 30, 'pass')], true);
  const mark = (await marks()).find((button) => button.style.insetInlineStart === '30%')!;
  expect(within(mark).getByText('(report-col-no-opinion)')).toBeInTheDocument();
  fireEvent.click(mark);
  const detail = document.querySelector<HTMLElement>('.lens-detail')!;
  expect(within(detail).getByText(/^\(report-bar-title: /)).toBeInTheDocument();
  expect(within(detail).getByText('(conv-vote-you-voted: (report-col-no-opinion))')).toBeInTheDocument();
  expect(screen.queryByText(/conv-p6-voted-pass|conv-vote-pass/)).not.toBeInTheDocument();
});
