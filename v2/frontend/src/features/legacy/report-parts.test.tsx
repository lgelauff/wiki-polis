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

/** Statement numbers, the timeline's counts and the contents (#728). Under qqx, so each
 *  line is shown to come from its key. */

const tally = {counts: {agree: 14, pass: 4, disagree: 2, voters: 20}, percentages: {agree: 70, pass: 20, disagree: 10}, belowFloor: false};

function statement(id: number, number: number | null): Statement {
  return {
    statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}.`, originalStatement: null, number, initial: tally, informed: tally,
    agreementShift: null, clearMajority: {round: 'informed', side: 'for'},
    viewerChoice: null, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  };
}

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
  statements: [statement(1, 7), statement(2, 3), statement(3, 5), statement(4, 2)],
  contributions: {statements: {published: 38, unpublished: 1}, arguments: 12, responses: {initial: 500, informed: 240}},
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

test('statement cards and Highlights rows carry the statement number; split ties go by number', async () => {
  const split = {counts: {agree: 8, pass: 4, disagree: 8, voters: 20}, percentages: {agree: 40, pass: 20, disagree: 40}, belowFloor: false};
  const even = (id: number, number: number): Statement => ({...statement(id, number), informed: split, clearMajority: null});
  renderReport({...base, statements: [even(1, 9), even(2, 4), statement(3, 6)]});
  await screen.findByRole('heading', {name: /\(report-split-heading\)/}, {timeout: 5000});

  const splitRows = [...document.querySelectorAll('.report-highlights tbody th')].map((row) => row.textContent);
  expect(splitRows).toEqual(['(report-statement-number: 7)Statement 3.', '(report-statement-number: 5)Statement 2.', '(report-statement-number: 10)Statement 1.']);
});

test('the timeline counts statements with a "+N" to the moderation note, arguments and responses, and dots a pause', async () => {
  const {container} = renderReport();
  await screen.findByRole('list', {name: '(report-timeline-aria)'}, {timeout: 5000});

  const steps = [...container.querySelectorAll('.report-steps > li')];
  const counts = steps.map((step) => [...step.querySelectorAll('.report-step-counts > li')].map((line) => line.textContent));
  expect(counts[0]).toEqual([
    '(conv-participant-count: 40)',
    '(report-timeline-statements: 38) (report-timeline-unpublished: 1)(report-timeline-unpublished-title: 1)',
    '(report-timeline-responses: 500)',
  ]);
  expect(counts[1]).toEqual(['(report-timeline-arguments: 12)', '(report-timeline-featured: 4)']);
  expect(counts[2]).toEqual(['(conv-participant-count: 30)', '(report-timeline-responses: 240)', '(report-timeline-featured: 4)']);
  expect(container.querySelector('.report-step-more')).toHaveAttribute('href', '#report-moderation');
  // Time passed between Explore and Arguments; Arguments ran straight into informed opinion.
  expect(steps.map((step) => step.classList.contains('report-step--pause'))).toEqual([true, false, false]);
});

test.each([
  ['a note with the same number', base, true],
  ['a note that counts something else', {...base, moderation: {excludedStatements: 2, excludedParticipants: 0}}, false],
  ['no note', {...base, resultsAvailable: false, participation: {...base.participation, matchedRounds: null}}, false],
])('with %s on the page, "+N" is a link to it or opens in place', async (_case, report, linked) => {
  const {container} = renderReport(report);
  await screen.findByRole('list', {name: '(report-timeline-aria)'}, {timeout: 5000});

  const more = container.querySelector('.report-step-more')!;
  expect(more.tagName).toBe(linked ? 'A' : 'DETAILS');
  if (!linked) expect(more.querySelector('summary')).not.toBeNull();
  // Every in-page link lands on something; nothing explains itself by tooltip only.
  for (const link of container.querySelectorAll('a[href^="#"]')) {
    expect(document.getElementById(link.getAttribute('href')!.slice(1))).not.toBeNull();
  }
  expect(container.querySelector('.report-steps [title]')).toBeNull();
});

test('"In this report" links to each part on the page', async () => {
  renderReport();
  const nav = await screen.findByRole('navigation', {name: '(report-contents-heading)'}, {timeout: 5000});
  const targets = within(nav).getAllByRole('link').map((link) => link.getAttribute('href'));
  // No arguments, families or landscape in this report: no link to them (#729).
  expect(targets).toEqual(['#report-highlights', '#report-responses', '#report-how-to-read']);
  for (const target of targets) expect(document.querySelector(target!)).not.toBeNull();
});

test.each([true, false])('the final report states zero removals even without ranked results (available=%s)', async (resultsAvailable) => {
  renderReport({...base, resultsAvailable,
    participation: {...base.participation, matchedRounds: null},
    moderation: {excludedStatements: null, excludedParticipants: 0}});
  expect(await screen.findByText('(report-moderation-parts: 0)')).toBeVisible();
  expect(screen.queryByText(/report-moderation-stmts/)).toBeNull();
});

test.each([
  {...base, publication: 'preview' as const},
  {...base, notPublished: true as const},
  {...base, moderation: {excludedStatements: null, excludedParticipants: null}},
])('unpublished or unavailable counts do not claim zero removals', async (report) => {
  renderReport(report);
  await screen.findByRole('heading', {name: '(report-howto-heading)'});
  expect(screen.queryByText(/report-moderation-parts/)).toBeNull();
});
