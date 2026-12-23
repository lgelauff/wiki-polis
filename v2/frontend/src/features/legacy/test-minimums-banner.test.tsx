import {Suspense, type ReactNode} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {beforeEach, expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage} from './final-report-page';
import {LegacyPreliminaryResultsPanel} from './preliminary-results-panel';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx} from '../../test/i18n';
import {server} from '../../test/server';

type Report = components['schemas']['ResultsReport'];

// Staging only (#741): results built with lowered minimums carry them, and every results
// page says so at the top, inside the part a saved copy is made from.
const LOWERED = {responses: 3, groupMembers: 3, smallCount: 1};

const report: Report = {
  slug: 'community-strategy', title: 'Community strategy', publication: 'final', resultsAvailable: true,
  openedAt: '2026-05-01T12:00:00Z', closedAt: '2026-06-01T12:00:00Z', phases: [],
  context: {phase: 'Report', status: 'final', method: 'Paired comparison.'},
  participation: {initialRound: 3, informedRound: 3},
  dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 3, lowerMinimums: LOWERED},
  moderation: {excludedStatements: 0, excludedParticipants: 0},
  statements: [],
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
};

function wrap(children: ReactNode) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale="qqx">{children}</MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function bannerOf(notes: HTMLElement[]) {
  return notes.find((note) => note.textContent?.includes('report-test-minimums-banner'));
}

beforeEach(() => renderAsQqx());

test('the report with lowered minimums says so in the part its saved copy is made from', async () => {
  wrap(<FinalReportLegacyPage report={report} />);
  const banner = bannerOf(await screen.findAllByRole('note', {}, {timeout: 5000}));
  expect(banner).toBeDefined();
  expect(banner!.closest('.report-page')).not.toBeNull();
  expect(banner!.textContent).toContain('3');
});

test('the report without lowered minimums has no such banner', async () => {
  const plain = {...report.dataAvailability};
  delete plain.lowerMinimums;
  wrap(<FinalReportLegacyPage report={{...report, dataAvailability: plain}} />);
  await screen.findAllByRole('heading', {}, {timeout: 5000});
  expect(document.body.textContent).not.toContain('report-test-minimums-banner');
});

test('the preliminary results with lowered minimums say so', async () => {
  server.use(http.get(new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
    () => HttpResponse.json({data: {...report, publication: 'preliminary', closedAt: null}})));
  wrap(<LegacyPreliminaryResultsPanel slug="community-strategy" />);
  expect(bannerOf(await screen.findAllByRole('note', {}, {timeout: 5000}))).toBeDefined();
});
