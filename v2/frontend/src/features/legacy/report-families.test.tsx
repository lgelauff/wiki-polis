import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage} from './final-report-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';

type Report = components['schemas']['ResultsReport'];
type Families = components['schemas']['ResultsStatementFamilies'];
type Wording = Families['list'][number]['wordings'][number];

/** Statement families in the final report (#729), under qqx. */

const tally = {counts: {agree: 14, pass: 4, disagree: 2, voters: 20}, percentages: {agree: 70, pass: 20, disagree: 10}, belowFloor: false};

function wording(number: number, depth: number, agree: number | null, change: Wording['change'] = null, seed = false): Wording {
  return {number, statement: `Wording ${number}.`, originalStatement: null, depth, seed, agree, change};
}

const families: Families = {
  statements: 14, families: 8, markPoints: 10,
  list: [
    {wordings: [wording(11, 0, 62, null, true), wording(14, 1, 52), wording(27, 1, 75, 'up'), wording(36, 2, null)]},
    {wordings: [wording(9, 0, 66), wording(34, 1, 59, 'down')]},
    ...[2, 3, 4, 5].map((root) => ({wordings: [wording(root, 0, 50), wording(root + 40, 1, 50)]})),
  ],
  edits: [
    {start: 'organizers', edits: 3, more: 1, less: 0},
    {start: 'participants', edits: 5, more: 0, less: 1},
  ],
};

const base: Report = {
  slug: 'families', title: 'Families', publication: 'final', resultsAvailable: true,
  openedAt: '2026-05-01T12:00:00Z', closedAt: '2026-07-01T12:00:00Z',
  phases: [{key: 'submission', state: 'ended', startedAt: '2026-05-02T09:00:00Z', endedAt: '2026-05-20T09:00:00Z'}],
  context: {phase: 'x', status: 'final', method: 'x'},
  participation: {initialRound: 40, informedRound: null},
  dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 10, informedRound: 'skipped'},
  moderation: {excludedStatements: 0, excludedParticipants: 0},
  statements: [{
    statementId: 11, featuredStatementId: 1, statement: 'Statement 1.', originalStatement: null, number: 11, initial: tally, informed: null,
    agreementShift: null, clearMajority: null,
    viewerChoice: null, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  }],
  statementFamilies: families,
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api', conversation: '/c/families', about: '/c/families/about'},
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

async function section() {
  const heading = await screen.findByRole('heading', {name: /\(report-families-heading\)/, level: 2}, {timeout: 5000});
  return heading.closest('section')!;
}

test('families: counts, five closed lines with the rest behind more, and a link in the contents', async () => {
  renderReport();
  const part = await section();

  expect(within(part).getByText('(report-families-count: 14, 8, 6)')).toBeInTheDocument();
  const lines = [...part.querySelectorAll(':scope > details.report-fam > summary')];
  expect(lines.map((line) => line.querySelector('.report-num')?.textContent)).toEqual([12, 10, 3, 4, 5].map((number) => `(report-statement-number: ${number})`));
  expect(lines[0]).toHaveTextContent('(report-families-wordings: 4)');
  const more = part.querySelector(':scope > details.report-more')!;
  expect(more.querySelector('summary')).toHaveTextContent('(report-hl-more: 1)');
  expect(more.querySelectorAll('details.report-fam')).toHaveLength(1);
  expect(screen.getByRole('navigation', {name: /\(report-contents-heading\)/})).toContainElement(
    screen.getByRole('link', {name: '(report-families-heading)'}));
  expect(untranslatedCopy([part], [...families.list.flatMap((family) => family.wordings.map((each) => each.statement))])).toEqual([]);
});

test('a family table indents edits, marks seeds, shows ? below the floor and links each mark', async () => {
  renderReport();
  const part = await section();
  const rows = [...part.querySelectorAll('details.report-fam')[0]!.querySelectorAll('tbody tr')];

  expect(rows.map((row) => row.querySelector('.report-num')?.textContent)).toEqual([12, 15, 28, 37].map((number) => `(report-statement-number: ${number})`));
  expect(rows[0]).toHaveTextContent('(report-families-seed)');
  expect(rows[1]).not.toHaveTextContent('(report-families-seed)');
  expect(rows[3]!.querySelector('.report-fam-unknown')).toHaveAttribute('title', '(report-families-too-few)');
  const mark = rows[2]!.querySelector('.report-fam-mark')!;
  expect(mark).toHaveAttribute('href', '#report-edits');
  expect(mark).toHaveAttribute('aria-label', '(report-families-up)');
  expect(part.querySelectorAll('details.report-fam')[1]!.querySelector('.report-fam-mark'))
    .toHaveAttribute('aria-label', '(report-families-down)');
});

test('a corrected statement in a family carries the letter, its correction and the note, as on its card (Q57)', async () => {
  const [first, ...rest] = families.list;
  const corrected = {...first!.wordings[1]!, statement: 'Wording fourteen.', originalStatement: 'Wording 14.'};
  renderReport({...base, statementFamilies: {...families, list: [
    {wordings: [first!.wordings[0]!, corrected, ...first!.wordings.slice(2)]}, ...rest,
  ]}});
  const part = await section();
  const rows = [...part.querySelectorAll('details.report-fam')[0]!.querySelectorAll('tbody tr')];

  expect(rows[1]!.querySelector('.report-num')).toHaveTextContent('(report-statement-number: 15a)');
  expect(rows[1]!.querySelector('del')).not.toBeNull();
  expect(rows[1]!.querySelector('ins')).not.toBeNull();
  expect(rows[1]!.querySelector('.report-corrected-note')).not.toBeNull();
  expect(rows[0]!.querySelector('.report-num')).toHaveTextContent('(report-statement-number: 12)');
  expect(rows[0]!.querySelector('.report-corrected-note')).toBeNull();
});

test('the edits table counts per kind of family', async () => {
  renderReport();
  const part = await section();
  const table = part.querySelector('#report-edits ~ table')!;

  expect([...table.querySelectorAll('tbody tr')].map((row) => row.textContent)).toEqual([
    '(report-edits-row-organizers)310', '(report-edits-row-participants)501',
  ]);
  expect(within(part).getByText('(report-edits-marks-points: 10, 10)')).toBeInTheDocument();
});

test('a report saved before the marks had a smallest change keeps its own note', async () => {
  const {markPoints: _omitted, ...saved} = families;
  renderReport({...base, statementFamilies: saved});
  const part = await section();

  expect(within(part).getByText('(report-edits-marks: 10)')).toBeInTheDocument();
});

test('without an edit the section says so and has no edits table', async () => {
  renderReport({...base, statementFamilies: {
    statements: 3, families: 3, list: [],
    edits: [{start: 'organizers', edits: 0, more: 0, less: 0}, {start: 'participants', edits: 0, more: 0, less: 0}],
  }});
  const part = await section();

  expect(within(part).getByText('(report-families-none)')).toBeInTheDocument();
  expect(within(part).queryByRole('heading', {name: '(report-edits-heading)'})).toBeNull();
});

test('without families from the server there is no section and no contents link', async () => {
  const {statementFamilies: _omitted, ...without} = base;
  renderReport(without);
  await screen.findByRole('heading', {name: /\(report-responses-heading\)/}, {timeout: 5000});

  expect(screen.queryByRole('heading', {name: /\(report-families-heading\)/})).toBeNull();
  expect(screen.queryByRole('link', {name: '(report-families-heading)'})).toBeNull();
});
