import {Component, Fragment, Suspense, type ComponentType, type ReactNode} from 'react';
import {focusManager, QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {delay, http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {ResultsRoute} from '../results/results-page';
import {afterEach, expect, test, vi} from 'vitest';

import {resultsReportQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {FinalReportLegacyPage, withoutOwnAnswers} from './final-report-page';
import {statementCsv} from './report-statements';
import {reportHtml, SNAPSHOT_OMIT} from './report-snapshot';
import {formatDate, formatDateTime} from '../../i18n/dates';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

/** The file a download would save, as its content; nothing is saved. */
const downloads = vi.hoisted(() => [] as string[]);
vi.mock('./report-snapshot', async (original) => ({
  ...await original<typeof import('./report-snapshot')>(),
  downloadFile: (content: string) => { downloads.push(content); },
}));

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

test('a site admin withdraws an earlier version after a confirmation; the list then marks it', async () => {
  const version = {id: 4, builtAt: '2026-07-01T12:00:00Z', link: '/c/community-strategy/report?version=4'};
  const path = '/api/v1/conversations/community-strategy/results/versions/4/withdrawal';
  const results = new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString();
  const posted: (string | null)[] = [];
  let withdrawn = false;
  const current = () => ({...report, earlierVersions: [
    {id: 5, builtAt: '2026-07-02T12:00:00Z', link: '/c/community-strategy/report?version=5'},
    {...version, ...(withdrawn ? {withdrawn: true} : {withdraw: path})},
  ]});
  server.use(
    http.get(results, () => HttpResponse.json({data: current()})),
    http.post(new URL(path, globalThis.location.origin).toString(), ({request}) => {
      posted.push(request.headers.get('X-CSRFToken'));
      withdrawn = true;
      return HttpResponse.json({data: current()});
    }),
  );
  const answers = [false, true];
  const confirm = vi.fn((_question: string) => answers.shift());
  vi.stubGlobal('confirm', confirm);
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/c/community-strategy/report']}>
        <Suspense fallback={null}><MessageProvider locale="en">
          <Routes><Route path="/c/:slug/report" element={<ResultsRoute />} /></Routes>
        </MessageProvider></Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  // One control: the version without a withdraw link, as every other reader gets it, has none.
  const button = await screen.findByRole('button', {name: message('report-version-withdraw')}, {timeout: 5000});
  const date = formatDateTime('en', version.builtAt);
  expect(button).toHaveAccessibleDescription(date);
  expect(screen.queryByText(message('report-version-withdrawn'), {exact: false, selector: 'span'})).toBeNull();
  fireEvent.click(button);
  expect(confirm).toHaveBeenCalledWith(message('report-version-withdraw-confirm').replace('$1', date));
  expect(posted).toEqual([]);
  fireEvent.click(button);
  expect(await screen.findByText(message('report-version-withdrawn'), {exact: false, selector: 'span'})).toBeVisible();
  expect(posted).toEqual(['test-csrf-token']);
  expect(screen.queryByRole('button', {name: message('report-version-withdraw')})).toBeNull();
  expect(screen.getByRole('link', {name: date})).toHaveAttribute('href', version.link);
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
    // Polis id 2 is #3 in the report, and so in its CSV.
    '3,More trees,false,unavailable,,,,published,52,0,48',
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

/** #327: the reader's own answers and pseudonym stay on the screen; the file and the
 *  printout are the reader's full view without them (owner, N8). Structural only. */
const personalStatement = (id: number, viewerChoice: components['schemas']['ResultsStatement']['viewerChoice']) => ({
  statementId: 100 + id, featuredStatementId: id, statement: `Statement ${id}`, originalStatement: null, initial: null,
  informed: {counts: {agree: 10, pass: 2, disagree: 8, voters: 20}, percentages: {agree: 50, pass: 10, disagree: 40}, belowFloor: false},
  number: id, agreementShift: null, clearMajority: null, viewerChoice, viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
});
const quadrants = {belowFloor: false, base: 20, percentages: [[40, 10], [30, 20]], counts: [[8, 2], [6, 4]]};
const personalReport: components['schemas']['ResultsReport'] = {
  ...report,
  resultsAvailable: true,
  participation: {initialRound: 30, informedRound: 30},
  dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: true, responseFloor: 10},
  statements: [personalStatement(1, 'agree'), personalStatement(2, 'disagree'), personalStatement(3, 'pass')],
  answerPairs: {default: {a: 1, b: 2}, pairs: [{a: 1, b: 2, grid: quadrants, quadrants}]},
  viewer: {participating: true, pseudonym: 'quiet-otter', revealState: 'open'},
  links: {...report.links, identityReveal: '/c/community-strategy/reveal'},
};

/** What marks the reader's own answers or names them: the marks on the support line and
 *  their legend, the own cell of a pair table, the "yours" column, the pseudonym. */
function ownMarks(root: ParentNode) {
  return [
    ...Array.from(root.querySelectorAll('.lens-mark')).filter((node) => !node.classList.contains('lens-mark--plain')),
    ...Array.from(root.querySelectorAll('.lens-legend, .lens-cell--own, .lens-cell-own, .reveal-callout')),
    ...Array.from(root.querySelectorAll('th')).filter((node) => node.textContent === message('results-lens-col-yours')),
  ].length + ((root as Element).textContent ?? (root as Document).body.textContent ?? '').split('quiet-otter').length - 1;
}

test('the HTML file carries no own answers and no pseudonym; the page keeps them', async () => {
  downloads.length = 0;
  renderReport(personalReport);
  const button = await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000});
  const page = document.querySelector('.report-page')!;
  expect(ownMarks(page)).toBeGreaterThan(0);
  const before = ownMarks(page);

  fireEvent.click(button);

  expect(downloads).toHaveLength(1);
  const html = downloads[0]!;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  expect(doc.querySelectorAll('.lens-mark')).not.toHaveLength(0);
  expect(ownMarks(doc.body)).toBe(0);
  expect(html).not.toContain('quiet-otter');
  expect(ownMarks(page)).toBe(before);
});

test('the printout carries no own answers and no pseudonym, from the button or the browser', async () => {
  let printed = -1;
  const print = vi.fn(() => { printed = ownMarks(document.querySelector('.report-page')!); });
  vi.stubGlobal('print', print);
  renderReport(personalReport);
  const button = await screen.findByRole('button', {name: message('report-print-pdf')}, {timeout: 5000});
  const page = () => document.querySelector('.report-page')!;
  const before = ownMarks(page());
  expect(before).toBeGreaterThan(0);

  fireEvent.click(button);
  expect(print).toHaveBeenCalledOnce();
  expect(printed).toBe(0);
  expect(ownMarks(page())).toBe(before);

  // The browser's own print command (Ctrl+P) goes around the button.
  act(() => { globalThis.dispatchEvent(new Event('beforeprint')); });
  expect(ownMarks(page())).toBe(0);
  act(() => { globalThis.dispatchEvent(new Event('afterprint')); });
  expect(ownMarks(page())).toBe(before);
});

/** The answer-pairs table opens on a pair chosen among the statements the reader answered;
 *  the file opens on the pair a reader without own answers gets (#327). */
test('the HTML file opens the answer-pairs table on the pair of a reader without own answers', async () => {
  downloads.length = 0;
  const steady = {counts: {agree: 16, pass: 2, disagree: 2, voters: 20}, percentages: {agree: 80, pass: 10, disagree: 10}, belowFloor: false};
  const table = (counts: number[][]) => ({belowFloor: false, base: 20, percentages: counts.map((row) => row.map((cell) => cell * 5)), counts});
  const pair = (a: number, b: number, counts: number[][]) => ({a, b, grid: table(counts), quadrants: table(counts)});
  renderReport({
    ...personalReport,
    statements: personalReport.statements.map((statement) => ({...statement, informed: steady})),
    // The server's default for this reader is (1, 2); the most even pair is (2, 3).
    answerPairs: {default: {a: 1, b: 2}, pairs: [pair(1, 2, [[8, 2], [6, 4]]), pair(1, 3, [[9, 1], [1, 9]]), pair(2, 3, [[5, 5], [5, 5]])]},
  });
  const button = await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000});
  const titles = (root: ParentNode) => Array.from(root.querySelectorAll('.lens-pairs .lens-grid-title'), (node) => node.textContent);
  const text = (index: number) => personalReport.statements[index]!.statement;
  const page = document.querySelector('.report-page')!;
  expect(titles(page)).toEqual([text(1), text(0)]);

  fireEvent.click(button);

  const doc = new DOMParser().parseFromString(downloads[0]!, 'text/html');
  expect(titles(doc.body)).toEqual([text(2), text(1)]);
  expect(titles(page)).toEqual([text(1), text(0)]);
});

test('saved and printed copies clear family authorship without changing the live view', () => {
  const wording = {viewerSubmitted: true};
  const cleaned = withoutOwnAnswers({
    ...personalReport,
    statementFamilies: {list: [{wordings: [wording]}]} as unknown as NonNullable<typeof personalReport.statementFamilies>,
  });
  expect(cleaned.statementFamilies!.list[0]!.wordings[0]!).toMatchObject({viewerSubmitted: false});
  expect(wording.viewerSubmitted).toBe(true);
});

test('every viewer* and personal* field is cleared, a field added later included', () => {
  const statement = {...personalStatement(1, 'agree'), personalDelta: {initial: 'agree', informed: 'agree', changed: false}, viewerLater: 'agree'};
  const cleaned = withoutOwnAnswers({
    ...personalReport,
    dataAvailability: {...personalReport.dataAvailability, personalLater: true} as typeof personalReport.dataAvailability,
    statements: [statement as typeof personalReport.statements[number]],
  });
  const own = (value: object) => Object.entries(value).filter(([key, field]) => /^(viewer|personal)[A-Z]/.test(key) && field !== null && field !== false);
  expect(own(cleaned.statements[0]!)).toEqual([]);
  expect(own(cleaned.dataAvailability)).toEqual([]);
  expect(Object.keys(cleaned.statements[0]!)).toContain('viewerLater');
});

test('Ctrl+P on the reveal callout link gives focus back to the link afterwards', async () => {
  renderReport(personalReport);
  await screen.findByRole('button', {name: message('report-print-pdf')}, {timeout: 5000});
  document.querySelector<HTMLElement>('.reveal-callout-link')!.focus();

  act(() => { globalThis.dispatchEvent(new Event('beforeprint')); });
  act(() => { globalThis.dispatchEvent(new Event('afterprint')); });

  expect(document.activeElement).toBe(document.querySelector('.reveal-callout-link'));
});

test('the copy without own answers does not say which wordings the reader submitted', () => {
  const wording = {viewerSubmitted: true};
  const cleaned = withoutOwnAnswers({
    ...personalReport,
    statementFamilies: {list: [{wordings: [wording]}]} as unknown as NonNullable<typeof personalReport.statementFamilies>,
  });
  expect(cleaned.statementFamilies!.list[0]!.wordings[0]!.viewerSubmitted).toBe(false);
});

const RESULTS_URL = new URL('/api/v1/conversations/community-strategy/results', location.origin).toString();

function openReport(client: ReturnType<typeof createQueryClient>, Boundary: ComponentType<{children: ReactNode}> = Fragment) {
  // The real retry rule, without its waiting time.
  client.setDefaultOptions({queries: {...client.getDefaultOptions().queries, retryDelay: 0}});
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/c/community-strategy/report']}>
        <Suspense fallback={null}><MessageProvider locale="en"><Boundary>
          <Routes><Route path="/c/:slug/report" element={<ResultsRoute />} /></Routes>
        </Boundary></MessageProvider></Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** Leaves the tab, answers the recheck on return with `answer`, and waits for its last try. */
async function returnToReport(client: ReturnType<typeof createQueryClient>, answer: () => Response) {
  let calls = 0;
  server.use(http.get(RESULTS_URL, async () => {
    calls += 1;
    await delay(50);
    return answer();
  }));
  focusManager.setFocused(false);
  act(() => focusManager.setFocused(true));
  await waitFor(() => {
    expect(calls).toBeGreaterThan(0);
    expect(client.isFetching({queryKey: ['results-report']})).toBe(0);
  });
}

afterEach(() => {
  focusManager.setFocused(undefined);
  vi.restoreAllMocks();
});

test.each([
  ['a good answer', (full: typeof report) => HttpResponse.json({data: {...full, title: 'Renamed'}}), 'Renamed'],
  ['a short outage', () => HttpResponse.json({error: {code: 'maintenance'}}, {status: 503}), report.title],
  ['a server error', () => new HttpResponse('<html>', {status: 502}), report.title],
  ['a lost connection', () => HttpResponse.error(), report.title],
])('a recheck on returning to the tab keeps the report and its open sections: %s', async (_, answer, title) => {
  // Enough rows that a section folds the rest away.
  const statements = Array.from({length: 12}, (_, index) => ({
    statementId: 40 + index, featuredStatementId: index + 1, number: index, statement: `Statement ${index}`, originalStatement: null,
    initial: null, informed: {counts: null, percentages: {agree: 80, pass: 0, disagree: 20}, belowFloor: false},
    agreementShift: null, clearMajority: {round: 'informed' as const, side: 'for' as const}, viewerChoice: null,
    viewerGroupChoice: null, viewerMatchesGroup: null, personalDelta: null,
  }));
  const full = {...report, resultsAvailable: true, statements};
  server.use(http.get(RESULTS_URL, () => HttpResponse.json({data: full})));
  const client = createQueryClient();
  openReport(client);
  const heading = await screen.findByRole('heading', {name: report.title, level: 1});
  const section = document.querySelector<HTMLDetailsElement>('details.report-more')!;
  section.open = true;

  await returnToReport(client, () => answer(full));
  await waitFor(() => expect(heading).toHaveTextContent(title));
  expect(heading).toBeInTheDocument();
  expect(section).toBeInTheDocument();
  expect(section.open).toBe(true);
});

class Caught extends Component<{children: ReactNode}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }
  render() { return this.state.failed ? <p>caught</p> : this.props.children; }
}

test.each([
  [401, 'unauthorized'], [403, 'forbidden'], [404, 'not_found'], [409, 'conflict'],
])('a recheck refused with %i takes the report off the screen', async (status, code) => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  server.use(http.get(RESULTS_URL, () => HttpResponse.json({data: report})));
  const client = createQueryClient();
  openReport(client, Caught);
  await screen.findByRole('heading', {name: report.title, level: 1});

  await returnToReport(client, () => HttpResponse.json({error: {code}}, {status}));
  await waitFor(() => expect(screen.queryByRole('heading', {name: report.title, level: 1})).toBeNull());
});

test('a first read that fails never shows a copy left from an earlier reader', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  const client = createQueryClient();
  client.setQueryData(resultsReportQuery(report.slug).queryKey, {...report, title: 'Private staff copy'});
  server.use(http.get(RESULTS_URL, () => HttpResponse.json({error: {code: 'maintenance'}}, {status: 503})));
  const shown = vi.fn();
  const watch = new MutationObserver(() => {
    if (document.body.textContent!.includes('Private staff copy')) shown();
  });
  watch.observe(document.body, {childList: true, subtree: true, characterData: true});
  openReport(client, Caught);
  expect(await screen.findByText('caught')).toBeVisible();
  watch.disconnect();
  expect(shown).not.toHaveBeenCalled();
});
