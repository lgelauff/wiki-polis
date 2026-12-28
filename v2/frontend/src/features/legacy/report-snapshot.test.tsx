import {Suspense} from 'react';
import {focusManager, QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {ResultsRoute} from '../results/results-page';
import {afterEach, expect, test, vi} from 'vitest';

import {resultsReportQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {FinalReportLegacyPage} from './final-report-page';
import {statementCsv} from './report-statements';
import {reportHtml, SNAPSHOT_OMIT} from './report-snapshot';
import {formatDate, formatDateTime} from '../../i18n/dates';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

/** The published report's file, print view and Regenerate (#759). Structural only. */
const report: components['schemas']['ResultsReport'] = {
  slug: 'community-strategy',
  title: 'Community strategy',
  publication: 'final',
  frozen: true,
  resultsAvailable: false,
  openedAt: '2026-05-01T12:00:00Z',
  closedAt: '2026-07-01T12:00:00Z',
  phases: [],
  context: {phase: 'Publish', status: 'final', method: 'Report'},
  participation: {initialRound: null, informedRound: null},
  dataAvailability: {detailedCounts: false, opinionGroups: false, personalLens: false, responseFloor: 10},
  moderation: {excludedStatements: null, excludedParticipants: null},
  statements: [],
  opinionGroups: [],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
};

function renderReport(value = report) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale="en"><FinalReportLegacyPage report={value} /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const message = (key: string) => testMessages[key]!;

afterEach(() => vi.unstubAllGlobals());

test('the published report offers its HTML file and the print view; a preview does not', async () => {
  const {unmount} = renderReport();
  expect(await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000})).toBeVisible();
  expect(screen.getByRole('button', {name: message('report-print-pdf')})).toBeVisible();
  expect(screen.queryByRole('button', {name: message('report-regenerate')})).toBeNull();
  unmount();

  renderReport({...report, notPublished: true});
  await screen.findByRole('heading', {name: report.title, level: 1}, {timeout: 5000});
  expect(screen.queryByRole('button', {name: message('report-download-html')})).toBeNull();
});

test('the print view opens every "more" first', async () => {
  const print = vi.fn(() => {
    expect(document.querySelectorAll('.report-page details:not([open])')).toHaveLength(0);
  });
  vi.stubGlobal('print', print);
  renderReport();
  const button = await screen.findByRole('button', {name: message('report-print-pdf')}, {timeout: 5000});
  const more = document.createElement('details');
  document.querySelector('.report-page')!.append(more);
  fireEvent.click(button);
  expect(print).toHaveBeenCalledOnce();
  expect(more.open).toBe(false);
});

test('a regenerated report gives the regeneration as its publication date', async () => {
  renderReport({...report, regeneratedAt: '2026-08-15T12:00:00Z'});
  await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000});
  const status = (date: string) => message('report-status-final').replace('$1', formatDate('en', date));
  expect(screen.getByText(status('2026-08-15T12:00:00Z'))).toBeVisible();
  expect(screen.queryByText(status(report.closedAt!))).toBeNull();
});

test('Regenerate, for a site admin only, asks first and then posts with the CSRF token', async () => {
  const posted: (string | null)[] = [];
  server.use(http.post(
    new URL('/api/v1/conversations/:slug/results/regeneration', globalThis.location.origin).toString(),
    ({request}) => {
      posted.push(request.headers.get('X-CSRFToken'));
      return HttpResponse.json({data: {...report, regeneratedAt: '2026-08-15T12:00:00Z'}});
    },
  ));
  const answers = [false, true];
  vi.stubGlobal('confirm', () => answers.shift());
  renderReport({...report, frozen: false, links: {...report.links, regenerate: '/api/v1/conversations/community-strategy/results/regeneration'}});

  const button = await screen.findByRole('button', {name: message('report-regenerate')}, {timeout: 5000});
  expect(screen.getByText(message('report-live-note'))).toBeVisible();
  fireEvent.click(button);
  expect(posted).toEqual([]);
  fireEvent.click(button);
  await waitFor(() => expect(posted).toEqual(['test-csrf-token']));
});

test('the HTML file is the report alone: actions left out, every "more" open, links absolute', () => {
  const root = document.createElement('div');
  root.innerHTML = `<div ${SNAPSHOT_OMIT}><button>x</button></div>`
    + '<h1>Report</h1><details><summary>more</summary><p>hidden</p></details><a href="/c/x/about">about</a>';
  document.body.append(root);
  const html = reportHtml(root, {title: 'A <title>', note: 'Saved from here.'});
  root.remove();

  const doc = new DOMParser().parseFromString(html, 'text/html');
  expect(html.startsWith('<!doctype html>')).toBe(true);
  expect(doc.title).toBe('A <title>');
  expect(doc.querySelector(`[${SNAPSHOT_OMIT}]`)).toBeNull();
  expect(doc.querySelector('button')).toBeNull();
  expect(doc.querySelector('script')).toBeNull();
  expect(doc.querySelector('details')!.open).toBe(true);
  expect(doc.querySelector('a')!.getAttribute('href')).toBe(new URL('/c/x/about', globalThis.location.href).href);
  expect(doc.querySelector('.report-snapshot-note')!.textContent).toBe('Saved from here.');
});

test('a reader sees the earlier versions, each opening on the report page', async () => {
  renderReport({...report, earlierVersions: [
    {id: 4, builtAt: '2026-07-01T12:00:00Z', link: '/c/community-strategy/report?version=4'},
  ]});
  expect(await screen.findByText(message('report-versions-heading'), {}, {timeout: 5000})).toBeVisible();
  expect(screen.getByRole('link', {name: formatDateTime('en', '2026-07-01T12:00:00Z')}))
    .toHaveAttribute('href', '/c/community-strategy/report?version=4');
});

test('an earlier version is marked as such and offers no Regenerate', async () => {
  renderReport({...report, links: {...report.links, regenerate: '/r'}, version: {builtAt: '2026-07-01T12:00:00Z', current: false}});
  const banner = await screen.findByRole('note', {}, {timeout: 5000});
  expect(banner).toHaveTextContent(message('report-version-banner').replace('$1', formatDateTime('en', '2026-07-01T12:00:00Z')));
  expect(screen.getByRole('button', {name: message('report-download-html')})).toBeVisible();
  expect(screen.queryByRole('button', {name: message('report-regenerate')})).toBeNull();
});

test('on a live report an organizer is told a site admin can regenerate; a reader is told nothing', async () => {
  const {unmount} = renderReport({...report, frozen: false, organizes: true});
  expect(await screen.findByText(message('report-live-note-organizer'), {}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByText(message('report-live-note'))).toBeNull();
  expect(screen.queryByRole('button', {name: message('report-regenerate')})).toBeNull();
  unmount();

  renderReport({...report, frozen: false});
  await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000});
  expect(screen.queryByText(message('report-live-note-organizer'))).toBeNull();
  expect(screen.queryByText(message('report-live-note'))).toBeNull();
});

test('opening the anonymous version fetches a separate public copy and hides the header identity', async () => {
  const calls: (string | null)[] = [];
  server.use(http.get(
    new URL('/api/v1/conversations/:slug/results', globalThis.location.origin).toString(),
    ({request}) => {
      const anon = new URL(request.url).searchParams.get('anon');
      calls.push(anon);
      return HttpResponse.json({data: anon === '1' ? report : {...report, links: {...report.links, regenerate: '/r'}}});
    },
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/c/community-strategy/report']}>
        <Suspense fallback={null}><MessageProvider locale="en">
          <Routes><Route path="/c/:slug/report" element={<ResultsRoute />} /></Routes>
        </MessageProvider></Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const action = await screen.findByRole('link', {name: message('report-anonymous')}, {timeout: 5000});
  expect(screen.getByText('Example editor')).toBeVisible();
  expect(action).toHaveAttribute('href', '/c/community-strategy/report?anon=1');
  fireEvent.click(action);
  await waitFor(() => expect(screen.queryByText('Example editor')).toBeNull());
  expect(await screen.findByRole('button', {name: message('report-download-html')})).toBeVisible();
  expect(calls).toEqual([null, '1']);
  expect(screen.queryByText('Example editor')).toBeNull();
  expect(screen.queryByRole('button', {name: message('report-regenerate')})).toBeNull();
});

test('PDFs warn only when the stored report uses lowered test thresholds', async () => {
  const {renderPublication} = await import('./report-publication');
  const render = (dataAvailability: typeof report.dataAvailability) => renderPublication({
    report: {...report, dataAvailability}, locale: 'en', catalogue: testMessages,
    builtAt: report.closedAt!, online: 'https://example.invalid/report',
  }, '');
  const lowered = {...report.dataAvailability, lowerMinimums: {
    responses: 3, groupMembers: 3, smallCount: 1, intermediateParticipants: 3, ownResponses: 3,
  }};
  expect(render(lowered)).toContain(message('report-pdf-test-minimums'));
  expect(render(report.dataAvailability)).not.toContain(message('report-pdf-test-minimums'));
});

test('the public PDF template keeps the HTML sections, all folds, and no reader actions', async () => {
  const {renderPublication} = await import('./report-publication');
  const online = 'https://example.invalid/c/community-strategy/report?version=3&anon=1';
  const markup = renderPublication({
    report: {
      ...report, resultsAvailable: true, title: '<img src="https://example.invalid/pixel">',
      dataAvailability: {...report.dataAvailability, detailedCounts: true},
      statements: [{
        statementId: 1, featuredStatementId: 1, statement: 'More trees', originalStatement: null,
        initial: null, informed: {counts: null, percentages: {agree: 52, pass: 10, disagree: 38}, belowFloor: false},
        number: 1, agreementShift: null, clearMajority: null, viewerChoice: null,
        viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
      }],
    },
    online, locale: 'en', catalogue: testMessages, builtAt: report.closedAt!,
  }, '');
  const doc = new DOMParser().parseFromString(markup, 'text/html');
  expect(doc.querySelector('h1')!.textContent).toBe('<img src="https://example.invalid/pixel">');
  expect(doc.querySelector('a')!.getAttribute('href')).toBe(online);
  expect(doc.querySelector('time')!.dateTime).toBe(report.closedAt);
  expect(doc.querySelector('nav a[href="#report-responses"]')).not.toBeNull();
  expect(doc.querySelector('#report-responses')).not.toBeNull();
  expect(doc.querySelector('details[open] .lens-table')!.textContent).toContain('More trees');
  expect(doc.querySelector('details:not([open]),button,form,img,script')).toBeNull();
});

test('only an available stored PDF gets a download link, including on earlier versions', async () => {
  const name = message('report-download-pdf');
  const {unmount} = renderReport();
  await screen.findByRole('button', {name: message('report-print-pdf')});
  expect(screen.queryByRole('link', {name})).toBeNull();
  unmount();
  const pdf = '/api/v1/conversations/community-strategy/results/versions/4/pdf';
  renderReport({...report, links: {...report.links, pdf}, version: {current: false, builtAt: report.closedAt!}});
  const download = await screen.findByRole('link', {name});
  expect(download).toHaveAttribute('href', pdf);
  expect(download).toHaveAttribute('download');
});

test('the statement dataset labels meta rows and keeps private and suppressed values out', async () => {
  const values = {
    ...report, resultsAvailable: true,
    statements: [{
      statementId: 45, featuredStatementId: 1, number: 2, statement: 'More trees', originalStatement: 'SECRET',
      initial: null, informed: {counts: null, percentages: {agree: 52, pass: 0, disagree: 48}, belowFloor: false},
      agreementShift: null, clearMajority: null, viewerChoice: 'agree' as const, viewerSubmitted: true,
      viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
    }],
    metaStatements: [{statement: '=hidden,"text"', tally: {
      counts: null, percentages: {agree: 88, pass: 12, disagree: 0}, belowFloor: true,
    }}],
  };
  const rows = statementCsv(values)?.split('\r\n');
  expect(rows?.[0]).toContain('number,statement,meta,explore_status');
  expect(rows?.slice(1)).toEqual([
    '2,More trees,false,unavailable,,,,published,52,0,48',
    ',"\'=hidden,""text""",true,withheld,,,,not_asked,,,', '',
  ]);
  expect(statementCsv({...values, publication: 'preview'})).toBeNull();
  expect(statementCsv({...values, resultsAvailable: false})).toBeNull();
  renderReport(values);
  expect(await screen.findByRole('button', {name: message('report-download-statements')})).toBeVisible();
});


test('dated reports recheck the reader, archive status and PDF on a return visit', async () => {
  const client = createQueryClient();
  const key = resultsReportQuery(report.slug, false, 3).queryKey;
  // Simulate revisiting an organizer's copy before the cache has been collected.
  client.setQueryData(key, {...report, title: 'Private staff copy'});
  let current = true;
  const path = '/api/v1/conversations/community-strategy/results/versions/3';
  const pdf = path + '/pdf';
  const calls: string[] = [];
  server.use(http.get(new URL(path, location.origin).toString(), ({request}) => {
    calls.push(request.cache);
    return HttpResponse.json({data: {
      ...report, version: {current, builtAt: report.closedAt},
      links: {...report.links, ...(!current && {pdf})},
    }});
  }));
  const {unmount} = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/c/community-strategy/report?version=3']}>
        <Suspense fallback={null}><MessageProvider locale="en">
          <Routes><Route path="/c/:slug/report" element={<ResultsRoute />} /></Routes>
        </MessageProvider></Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(screen.queryByText('Private staff copy')).toBeNull();
  expect(await screen.findByRole('heading', {name: report.title, level: 1})).toBeVisible();
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByRole('link', {name: message('report-download-pdf')})).toBeNull();
  try {
    focusManager.setFocused(false);
    current = false;
    focusManager.setFocused(true);
    expect(await screen.findByRole('note')).toBeVisible();
    expect(screen.getByRole('link', {name: message('report-download-pdf')})).toHaveAttribute('href', pdf);
    expect(calls).toEqual(['no-store', 'no-store']);
  } finally {
    focusManager.setFocused(undefined);
    unmount();
  }
});
