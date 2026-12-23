import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes, useLocation} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminReportPreviewPage} from './admin-report-preview-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

const PREVIEW_URL = new URL('/api/v1/admin/conversations/7/report-preview', globalThis.location.origin).toString();

const preview: components['schemas']['ResultsReport'] = {
  slug: 'community-strategy',
  title: 'Community strategy',
  publication: 'preview',
  resultsAvailable: false,
  openedAt: '2026-05-01T12:00:00Z',
  closedAt: null,
  phases: [],
  context: {phase: 'x', status: 'provisional', method: 'x', sources: ['submission', 'informed_voting']},
  participation: {initialRound: null, informedRound: null, matchedRounds: null},
  dataAvailability: {detailedCounts: false, opinionGroups: false, personalLens: false, responseFloor: 10, informedRound: 'included'},
  moderation: {excludedStatements: 0, excludedParticipants: 0},
  statements: [],
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api/v1/admin/conversations/7/report-preview', conversation: '/admin/conversations/7', about: '/c/community-strategy/about'},
};

function Where() {
  return <output aria-label="location">{useLocation().pathname}</output>;
}

/** The preview route and a stand-in console page, so a test can leave and reopen it. */
function renderAt(path: string, client = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <Routes>
              <Route path="/admin/conversations/7/report-preview" element={<AdminReportPreviewPage conversationId={7} />} />
              <Route path="*" element={<Where />} />
            </Routes>
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('every open of the preview fetches it once, so reopening shows live numbers', async () => {
  let hits = 0;
  server.use(http.get(PREVIEW_URL, () => {
    hits += 1;
    return HttpResponse.json({data: preview});
  }));
  const client = createQueryClient();

  const first = renderAt('/admin/conversations/7/report-preview', client);
  expect(await screen.findByRole('note', {}, {timeout: 5000})).toBeVisible();
  first.unmount();
  renderAt('/admin/conversations/7/report-preview', client);
  expect(await screen.findByRole('note', {}, {timeout: 5000})).toBeVisible();

  expect(hits).toBe(2);
});

test('the preview names itself in the browser tab', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data: preview})));
  renderAt('/admin/conversations/7/report-preview');

  await screen.findByRole('note', {}, {timeout: 5000});
  await waitFor(() => expect(document.title).toContain(testMessages['report-subtitle-preview']!));
  expect(document.title).toContain('Community strategy');
});

test('once the report is published, the preview goes to the published report', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json(
    {error: {code: 'conversation_closed', message: 'The report is already published.', details: {report: '/c/community-strategy/report'}}},
    {status: 409},
  )));
  renderAt('/admin/conversations/7/report-preview');

  expect(await screen.findByLabelText('location', {}, {timeout: 5000})).toHaveTextContent('/c/community-strategy/report');
  expect(screen.queryByRole('note')).toBeNull();
});

/** Production, 2026-12-21: a preview link made before the consultation moved on answered 409
 *  ('conflict'), the access boundary rethrew it and the whole page went blank. */
test('a preview the server will not build now says so and links back to the overview', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json(
    {error: {code: 'conflict', message: 'The report cannot be published now.'}},
    {status: 409},
  )));
  renderAt('/admin/conversations/7/report-preview?mode=final');

  expect(await screen.findByRole('alert', {}, {timeout: 10_000}))
    .toHaveTextContent(testMessages['adminconv-preview-unavailable']!);
  expect(screen.getByRole('link', {name: new RegExp(testMessages['admin-shell-overview']!)}))
    .toHaveAttribute('href', expect.stringMatching(/\/admin\/conversations\/7$/));
  expect(screen.queryByRole('note')).toBeNull();
});

const SWITCH = {
  previewPreliminary: '/admin/conversations/7/report-preview',
  previewFinal: '/admin/conversations/7/report-preview?mode=final',
};

/** #734: a site admin switches between the two versions; the open one is marked current. */
test.each([
  ['/admin/conversations/7/report-preview', {...preview, links: {...preview.links, ...SWITCH}, previewStatus: {participantsSee: 'now' as const, phase: null}}, 'previewPreliminary' as const],
  ['/admin/conversations/7/report-preview?mode=final', {...preview, publication: 'final' as const, notPublished: true as const, links: {...preview.links, ...SWITCH}}, 'previewFinal' as const],
])('the preview at %s links both versions and marks the open one', async (path, data, current) => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data})));
  renderAt(path);

  const versions = await screen.findByRole('navigation', {name: testMessages['report-preview-version-aria']!}, {timeout: 5000});
  const links = within(versions).getAllByRole('link');
  expect(links.map((link) => link.getAttribute('href'))).toEqual([SWITCH.previewPreliminary, SWITCH.previewFinal]);
  expect(links.filter((link) => link.getAttribute('aria-current') === 'page').map((link) => link.getAttribute('href'))).toEqual([SWITCH[current]]);
});

test('without the switch links (an organizer, or no final version yet) there is no switch', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data: {...preview, previewStatus: {participantsSee: 'never', phase: null}}})));
  renderAt('/admin/conversations/7/report-preview');

  await screen.findByRole('note', {}, {timeout: 5000});
  expect(testMessages['report-preview-version-aria']).toBeTruthy();
  expect(screen.queryByRole('navigation', {name: testMessages['report-preview-version-aria']!})).toBeNull();
});

/** #734: each version says when participants see it. Which message is checked, not its wording. */
test.each([
  [{previewStatus: {participantsSee: 'now' as const, phase: null}}, 'report-preview-seen-now'],
  [{previewStatus: {participantsSee: 'never' as const, phase: null}}, 'report-preview-seen-never'],
  [{publication: 'final' as const, notPublished: true as const}, 'report-preview-seen-at-close'],
])('the preview says when participants see it (%o)', async (fields, key) => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data: {...preview, ...fields}})));
  renderAt('/admin/conversations/7/report-preview');

  expect(testMessages[key]).toBeTruthy();
  expect(await screen.findByText(testMessages[key]!, {}, {timeout: 5000})).toBeVisible();
});

test('before the Report phase the status line names the phase from which participants see it', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data: {...preview, previewStatus: {participantsSee: 'fromPhase', phase: 'public_results'}}})));
  renderAt('/admin/conversations/7/report-preview');

  const template = testMessages['report-preview-seen-from'];
  expect(template).toBeTruthy();
  const expected = template!.replace('$1', testMessages['phase-label-public_results']!);
  expect(await screen.findByText(expected, {}, {timeout: 5000})).toBeVisible();
});
