import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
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
function renderAt(path: string, client = createQueryClient(), siteAdmin = false) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <Routes>
              <Route path="/admin/conversations/7/report-preview" element={<AdminReportPreviewPage conversationId={7} siteAdmin={siteAdmin} />} />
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

test('site admins compare the participant views without leaving the preview or publishing', async () => {
  const reads: string[] = [];
  server.use(http.get(PREVIEW_URL, ({request}) => {
    const {searchParams} = new URL(request.url);
    reads.push(searchParams.toString());
    const final = searchParams.get('mode') === 'final';
    return HttpResponse.json({data: {
      ...preview,
      publication: final ? 'final' : 'preliminary',
      participantVisibility: final ? 'publication' : 'visible',
      ...(final ? {notPublished: true} : {}),
    }});
  }));
  renderAt('/admin/conversations/7/report-preview?view=participant', createQueryClient(), true);
  expect(await screen.findByText(testMessages['adminconv-preview-visible']!)).toBeVisible();
  expect(screen.getByText(testMessages['conv-tab-preliminary']!)).toBeVisible();
  fireEvent.click(screen.getByRole('link', {name: testMessages['adminconv-preview-final']!}));
  expect(await screen.findByText(testMessages['adminconv-preview-at-publication']!)).toBeVisible();
  expect(screen.getByRole('link', {name: testMessages['adminconv-preview-final']!})).toHaveAttribute('aria-current', 'page');
  expect(screen.queryByText(testMessages['conv-tab-preliminary']!)).toBeNull();
  expect(reads).toEqual(['view=participant', 'mode=final&view=participant']);
});

test('the organizer preview has no participant comparison switch', async () => {
  server.use(http.get(PREVIEW_URL, () => HttpResponse.json({data: preview})));
  renderAt('/admin/conversations/7/report-preview');
  await screen.findByRole('note');
  expect(screen.queryByRole('navigation', {name: testMessages['adminconv-preview-versions']!})).toBeNull();
});
