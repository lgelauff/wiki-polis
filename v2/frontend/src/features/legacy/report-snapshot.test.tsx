import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage, withoutOwnAnswers} from './final-report-page';
import {embedPhaseSymbols, reportHtml, SNAPSHOT_OMIT} from './report-snapshot';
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

test('a site admin sees the earlier versions, each opening on the report page', async () => {
  renderReport({...report, links: {...report.links, regenerate: '/r'}, earlierVersions: [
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

  await waitFor(() => expect(downloads).toHaveLength(1));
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

  await waitFor(() => expect(downloads).toHaveLength(1));
  const doc = new DOMParser().parseFromString(downloads[0]!, 'text/html');
  expect(titles(doc.body)).toEqual([text(2), text(1)]);
  expect(titles(page)).toEqual([text(1), text(0)]);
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

/** The phase symbols are masks the styles name by address; opened from disk, the file has no
 *  site to load them from. */
const symbolUrl = (name: string) => new URL(`/static/img/phases/${name}.svg`, globalThis.location.origin).toString();

test('the HTML file carries the phase symbols its styles use', async () => {
  downloads.length = 0;
  const svg = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h1" stroke="#000"/></svg>';
  server.use(http.get(symbolUrl('explore'), () => HttpResponse.text(svg)));
  const style = document.createElement('style');
  style.textContent = '.phase-symbol--explore { --phase-symbol-url: url("/static/img/phases/explore.svg"); }';
  document.head.append(style);
  try {
    renderReport();
    fireEvent.click(await screen.findByRole('button', {name: message('report-download-html')}, {timeout: 5000}));
    await waitFor(() => expect(downloads).toHaveLength(1));
  } finally {
    style.remove();
  }
  expect(downloads[0]).not.toContain('/static/img/phases/');
  const data = /--phase-symbol-url:\s*url\("data:image\/svg\+xml,([^"]+)"\)/.exec(downloads[0]!);
  expect(decodeURIComponent(data![1]!)).toBe(svg);
});

test('a phase symbol that cannot be loaded keeps its address; the others are embedded', async () => {
  server.use(
    http.get(symbolUrl('explore'), () => HttpResponse.text('<svg/>')),
    http.get(symbolUrl('report'), () => new HttpResponse(null, {status: 404})),
    http.get(symbolUrl('dataset'), () => HttpResponse.error()),
  );
  // Without quotes, as the build writes them.
  const html = await embedPhaseSymbols(['explore', 'report', 'dataset'].map((name) => `url(/static/img/phases/${name}.svg)`).join(' '));
  expect(html).toBe('url("data:image/svg+xml,%3Csvg%2F%3E") url(/static/img/phases/report.svg) url(/static/img/phases/dataset.svg)');
});
