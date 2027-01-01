import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {FinalReportLegacyPage, publishedArguments} from './final-report-page';
import {reportHtml} from './report-snapshot';
import {formatDate} from '../../i18n/dates';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx} from '../../test/i18n';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';
import dutch from '../../../../i18n/nl.json';

/** The page takes its report as a prop, so this renders the screen itself rather than
 *  booting the whole app: only the session and the catalogue are fetched. */
const reportFixture: components['schemas']['ResultsReport'] = {
  slug: 'community-strategy',
  title: 'Community strategy',
  publication: 'final',
  resultsAvailable: true,
  openedAt: '2026-05-01T12:00:00Z',
  closedAt: '2026-07-01T12:00:00Z',
  phases: [
    {key: 'submission', state: 'ended', startedAt: '2026-05-02T09:00:00Z', endedAt: '2026-05-20T09:00:00Z'},
    {key: 'featured_selection', state: 'ended', startedAt: null, endedAt: null},
    {key: 'argument_mapping', state: 'running', startedAt: '2026-06-01T09:00:00Z', endedAt: null},
    {key: 'public_results', state: 'not_started', startedAt: null, endedAt: null},
  ],
  // Deliberately unlike the catalogue's English, so a page echoing the server shows the marker.
  context: {phase: 'SERVER ENGLISH', status: 'final', method: 'SERVER ENGLISH'},
  participation: {initialRound: 25, informedRound: 22, matchedRounds: null},
  dataAvailability: {detailedCounts: true, opinionGroups: true, personalLens: false, responseFloor: 10},
  moderation: {excludedStatements: 1, excludedParticipants: 0},
  statements: [{
    statementId: 131,
    featuredStatementId: 31,
    statement: 'Regional communities should share infrastructure funding.',
    originalStatement: null,
    initial: {counts: {agree: 12, pass: 3, disagree: 5, voters: 20}, percentages: {agree: 60, pass: 15, disagree: 25}, belowFloor: false},
    informed: {counts: {agree: 14, pass: 4, disagree: 2, voters: 20}, percentages: {agree: 70, pass: 20, disagree: 10}, belowFloor: false},
    // The informed 70% qualifies. Exercise the visible result, independent of the folded example.
    number: 14, agreementShift: 10, clearMajority: {round: 'informed', side: 'for'},
    viewerChoice: null,
    viewerGroupChoice: null,
    viewerMatchesGroup: null,
    personalDelta: null,
  }],
  opinionGroups: [{
    // Unlike the catalogue's "Group $1", so the server's label cannot pass for the mapped one.
    label: 'SERVER GROUP',
    memberCount: 11,
    positions: [{choice: 'agree', statement: 'Shared maintenance matters.', percentage: 82}],
  }],
  viewer: {participating: true, pseudonym: 'quiet-otter', revealState: 'open'},
  links: {
    self: '/api/v1/conversations/community-strategy/results',
    conversation: '/c/community-strategy',
    about: '/c/community-strategy/about',
    identityReveal: '/c/community-strategy/reveal',
  },
};

function renderReport(report = reportFixture, locale = 'en') {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale={locale}><FinalReportLegacyPage report={report} /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('renders the final report from the catalogue English', async () => {
  renderReport();

  expect(await screen.findByRole('heading', {name: 'Methodology'}, {timeout: 5000})).toBeVisible();
  expect(document.title).toBe('Final results report — Community strategy — Proto');
  expect(screen.getByText('1 featured statement', {selector: '.report-step-counts li'})).toBeVisible();
  expect(screen.getByText('· 11 participants')).toBeVisible();
  expect(screen.getByText('Moderation applied: 1 statement excluded')).toBeVisible();
  expect(screen.getAllByText('60% agree · 15% no opinion · 25% disagree · 20 responses')[0]).toBeVisible();
  expect(screen.getByText(/Your participation is recorded under pseudonym/)).toHaveTextContent('quiet-otter');
  // Participant- and organizer-authored content is never routed through the catalogue.
  expect(screen.getByRole('heading', {name: 'Community strategy'})).toBeVisible();
  expect(screen.getAllByText('Regional communities should share infrastructure funding.')[0]).toBeVisible();
  expect(screen.getByText('Shared maintenance matters.', {selector: 'bdi'})).toBeVisible();
});

test('renders report text from the catalogue, not from source literals', async () => {
  // Non-vacuity: serve deliberately different English for keys spread across the page --
  // a heading, a table label, a parameterised count, a plural, an inline-markup paragraph
  // and an enum badge. None of these assertions can pass against a hardcoded literal.
  server.use(
    http.get(
      new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
      () => HttpResponse.json({
        ...testMessages,
        'report-methodology-heading': 'CATALOGUE METHOD SECTION',
        'report-timeline-featured': 'Featured count is $1',
        'report-bar-shares': '$1 in favour, $2 against, $3 abstaining, over $4 {{PLURAL:$4|ballot|ballots}}',
        'reveal-callout-open-text': 'Computed as <em>CATALOGUE FORMULA</em> for $1.',
        'report-badge-agree': 'in favour',
        'report-status-final': 'CATALOGUE STATUS',
      }),
    ),
  );

  renderReport();

  expect(await screen.findByRole('heading', {name: 'CATALOGUE METHOD SECTION'}, {timeout: 5000})).toBeVisible();
  expect(screen.getAllByText('Featured count is 1')[0]).toBeVisible();
  expect(screen.getAllByText('60% in favour, 25% against, 15% abstaining, over 20 ballots')[0]).toBeVisible();
  expect(screen.getAllByText('in favour')[0]).toBeVisible();
  expect(screen.getByText('CATALOGUE STATUS')).toBeVisible();
  // Inline markup in a catalogue message stays markup rather than being escaped into text.
  expect(within(screen.getByText(/Computed as/)).getByText('CATALOGUE FORMULA').tagName).toBe('EM');
  expect(screen.queryByRole('heading', {name: 'Methodology'})).not.toBeInTheDocument();
});

test('the reading guide names its phase and method from the catalogue, not the server', async () => {
  renderReport();
  // Catches the payload's English phase or method reaching the page, and the wrong output's
  // definition being used for a final report.
  const guide = (await screen.findByRole('heading', {name: 'How this was counted'}, {timeout: 5000})).closest('.output-context')!;
  expect(guide).toHaveTextContent(`Produced in${testMessages['output-report-phase']}`);
  expect(guide).toHaveTextContent(testMessages['output-report-method']!);
  expect(guide).not.toHaveTextContent('SERVER ENGLISH');
});

test('opinion groups are numbered from the catalogue, not the server label', async () => {
  renderReport();
  // Catches the server's group label rendering in place of report-group-label.
  expect((await screen.findAllByText(/Group 1/, {selector: '.results-group-heading'}))[0]).toBeInTheDocument();
  expect(document.body.textContent).not.toContain('SERVER GROUP');
  expect(document.querySelector('.results-group-heading + .results-text'))
    .toHaveTextContent('Of this group’s responses to “Shared maintenance matters.”, 82% were “agree”.');
});

test('under nl, the whole percentages from the server are written the Dutch way', async () => {
  // The server rounds once to whole percent (#233); the page adds no decimals of its own.
  server.use(http.get(new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(), () => HttpResponse.json(dutch)));
  const first = reportFixture.statements[0]!;
  renderReport({
    ...reportFixture,
    statements: [{...first, initial: {counts: first.initial!.counts, percentages: {agree: 63, pass: 15, disagree: 22}, belowFloor: false}, agreementShift: 8}],
  }, 'nl');

  // The label under the bar is a new message with no Dutch translation yet; the tooltip has one.
  expect((await screen.findAllByTitle('Eens 63% · Oneens 22% · Overgeslagen 15%', {}, {timeout: 5000}))[0]).toBeInTheDocument();
  expect(screen.getByText('82%')).toBeVisible();
});

test('the clear-majority list holds what the server listed: agree then disagree, each marked (#699)', async () => {
  const first = reportFixture.statements[0]!;
  const statementAt = (offset: number, text: string) => ({...first, statementId: first.statementId + offset, featuredStatementId: first.featuredStatementId! + offset, statement: text, number: null});
  const listed = (side: 'for' | 'against') => ({round: 'informed' as const, side});
  const against = {counts: {agree: 1, pass: 1, disagree: 18, voters: 20}, percentages: {agree: 5, pass: 5, disagree: 90}, belowFloor: false};
  renderReport({...reportFixture, statements: [
    {...statementAt(0, 'Against.'), informed: against, clearMajority: listed('against')},
    {...statementAt(1, 'For, first.'), clearMajority: listed('for')},
    {...statementAt(2, 'For, second.'), clearMajority: listed('for')},
    {...statementAt(3, 'Not listed.'), clearMajority: null},
  ]});

  const heading = await screen.findByRole('heading', {name: new RegExp(`^${testMessages['report-clear-majority']}`)}, {timeout: 5000});
  const section = heading.closest<HTMLElement>('.report-section')!;
  const rows = Array.from(section.querySelectorAll<HTMLElement>('.report-stmt-text')).filter((row) => row.querySelector('.report-clear-majority-mark'));
  // Agree first (70% each: ties in statement order), then disagree; nothing the server did not list.
  expect(rows.map((row) => row.firstChild?.textContent)).toEqual(['For, first.', 'For, second.', 'Against.']);
  // Every listed statement is marked, a check on the agree side and a cross on the other.
  const marks = Array.from(section.querySelectorAll<HTMLElement>('.report-clear-majority-mark'));
  expect(marks.map((mark) => mark.className)).toEqual([
    'report-clear-majority-mark report-clear-majority-mark--for',
    'report-clear-majority-mark report-clear-majority-mark--for',
    'report-clear-majority-mark report-clear-majority-mark--against',
  ]);
  // Named for screen readers, not by the glyph; each side has its own name.
  expect(marks[0]!.querySelector('[aria-hidden="true"]')).toHaveTextContent('✓');
  expect(marks[2]!.querySelector('[aria-hidden="true"]')).toHaveTextContent('✗');
  // Read after the statement text with a separator, so the two do not run together.
  for (const mark of marks) expect(mark.querySelector('.sr-only')?.textContent).toBe(`, ${mark.getAttribute('title')}`);
  expect(marks[0]!.getAttribute('title')).not.toBe(marks[2]!.getAttribute('title'));
  // Each side under its own subheading, agree first.
  const subheadings = Array.from(section.querySelectorAll('h4')).map((node) => node.textContent);
  expect(subheadings).toEqual([testMessages['report-clear-majority-agree-heading'], testMessages['report-clear-majority-disagree-heading']]);
  expect(section.querySelectorAll('h4')[1]!.nextElementSibling).toHaveTextContent('Against.');
  // The informed round set the list: each card also shows its Explore bar, each marked with its round.
  const card = section.querySelectorAll('.report-card')[0]!;
  expect(card.querySelectorAll('.p6-vote-bar')).toHaveLength(2);
  expect([...card.querySelectorAll('.report-sym')].map((symbol) => symbol.getAttribute('aria-label'))).toEqual([testMessages['phase-label-submission'], testMessages['phase-label-informed_voting']]);
});

test('with no informed round, the Explore round sets the list and each row has one bar (#699)', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({...reportFixture, statements: [
    {...first, informed: null, agreementShift: null, clearMajority: {round: 'initial', side: 'for'}},
  ]});

  const heading = await screen.findByRole('heading', {name: new RegExp(`^${testMessages['report-clear-majority']}`)}, {timeout: 5000});
  const card = heading.closest<HTMLElement>('.report-section')!.querySelector('.report-card')!;
  expect(card.querySelectorAll('.p6-vote-bar')).toHaveLength(1);
  // No Against rows, so no subheading for them.
  expect(screen.getByRole('heading', {name: testMessages['report-clear-majority-agree-heading']!})).toBeVisible();
  expect(screen.queryByRole('heading', {name: testMessages['report-clear-majority-disagree-heading']!})).toBeNull();
});

test('a tally the server withheld shows "fewer than" and no bar or number', async () => {
  const first = reportFixture.statements[0]!;
  const withheld = {counts: null, percentages: null, belowFloor: true};
  // The informed round lists it; its Explore tally was withheld.
  renderReport({...reportFixture, statements: [{...first, initial: withheld, agreementShift: null, clearMajority: {round: 'informed', side: 'for'}}]});

  const heading = await screen.findByRole('heading', {name: new RegExp(`^${testMessages['report-clear-majority']}`)}, {timeout: 5000});
  const card = heading.closest<HTMLElement>('.report-section')!.querySelector<HTMLElement>('.report-card')!;
  const [explore, informed] = [...card.querySelectorAll<HTMLElement>('.report-card-bar')];
  expect(within(explore!).getByText('fewer than 10 responses')).toBeVisible();
  expect(explore!.querySelector('.p6-vote-bar')).toBeNull();
  expect(explore).not.toHaveTextContent('%');
  expect(informed!.querySelector('.p6-vote-bar')).not.toBeNull();
});

test('the public view shows percentages without the number of responses', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({
    ...reportFixture,
    statements: [{...first, initial: {...first.initial!, counts: null}, informed: {...first.informed!, counts: null}}],
    opinionGroups: [],
    viewer: {participating: false, pseudonym: null, revealState: null},
  });

  expect((await screen.findAllByText('60% agree · 15% no opinion · 25% disagree', {}, {timeout: 5000}))[0]).toBeVisible();
  for (const label of document.querySelectorAll('.p6-bar-label')) {
    expect(label).not.toHaveTextContent(/\d+ responses/);
  }
});

test('the public view leaves out the both-rounds count when the server omits it', async () => {
  // Outside the full report after close the server leaves matchedRounds out (not null).
  const {matchedRounds: _omitted, ...publicParticipation} = reportFixture.participation;
  renderReport({
    ...reportFixture,
    participation: publicParticipation,
    viewer: {participating: false, pseudonym: null, revealState: null},
  });

  expect(await screen.findByRole('heading', {name: testMessages['report-participation-heading']!}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByText(testMessages['report-participation-both']!)).toBeNull();
});

/** A preview comes before the final report: percentages are bands and the shift is withheld. */
const previewFixture: components['schemas']['ResultsReport'] = {
  ...reportFixture,
  publication: 'preview',
  closedAt: null,
  context: {...reportFixture.context, status: 'provisional'},
  statements: [{
    ...reportFixture.statements[0]!,
    initial: {counts: {agree: null, pass: null, disagree: null, voters: {lower: 20, upper: 24}}, percentages: {agree: {lower: 60, upper: 70}, pass: {lower: 10, upper: 20}, disagree: {lower: 20, upper: 30}}, belowFloor: false},
    informed: {counts: {agree: null, pass: null, disagree: null, voters: {lower: 20, upper: 24}}, percentages: {agree: {lower: 70, upper: 80}, pass: {lower: 20, upper: 30}, disagree: {lower: 10, upper: 20}}, belowFloor: false},
    number: null, agreementShift: null, clearMajority: null,
  }],
  opinionGroups: [{
    label: 'SERVER GROUP', memberCount: {lower: 10, upper: 14},
    positions: [{choice: 'agree', statement: 'Shared maintenance matters.', percentage: {lower: 80, upper: 90}}],
  }],
  viewer: {participating: false, pseudonym: null, revealState: null},
  links: {...reportFixture.links, conversation: '/admin/conversations/7'},
};

test('the final report preview is the final report with the unpublished banner (#738)', async () => {
  renderReport({...reportFixture, notPublished: true});

  const notes = await screen.findAllByRole('note', {}, {timeout: 5000});
  const banner = notes.find(note => note.classList.contains('report-preview-banner'));
  expect(banner).toHaveTextContent(stripTags(testMessages['report-preview-banner']!));
  expect(document.querySelector('.report-badge--preview')).toBeNull();
  // Not published, so it claims no publication date.
  expect(screen.getByText(testMessages['report-status-preview']!)).toBeVisible();
});

test('a site admin preview is marked as unpublished and never as final', async () => {
  renderReport(previewFixture);

  const notes = await screen.findAllByRole('note', {}, {timeout: 5000});
  const banner = notes.find(note => note.classList.contains('report-preview-banner'));
  expect(banner).toHaveTextContent(stripTags(testMessages['report-preview-banner']!));
  expect(document.querySelector('.report-badge--preview')).toHaveTextContent(testMessages['report-badge-preview']!);
  expect(screen.getByText(testMessages['report-subtitle-preview']!)).toBeVisible();
  expect(screen.getByText(testMessages['report-status-preview']!)).toBeVisible();
  expect(screen.getByText(testMessages['report-method-preview']!)).toBeVisible();
  for (const key of ['report-badge-final', 'report-status-final', 'report-subtitle', 'output-report-method'] as const) {
    expect(screen.queryByText(testMessages[key]!)).toBeNull();
  }
  // The back link returns to the admin console, where the preview was opened.
  expect(screen.getByRole('link', {name: /Community strategy/})).toHaveAttribute('href', '/admin/conversations/7');
});

test('under qqx, a preview shows bands, draws each bar from the band middles and gives no shift', async () => {
  renderAsQqx();
  const majority = {...previewFixture, statements: [{...previewFixture.statements[0]!, clearMajority: {round: 'informed' as const, side: 'for' as const}}]};
  const {container} = renderReport(majority, 'qqx');

  const band = (lower: number) => `(results-percent-band: ${lower}%, ${lower + 10}%)`;
  // The number of responses is a range before close, and the disagree share is in the label.
  const responses = '(results-count-range: 20, 24)';
  expect((await screen.findAllByText(`(report-bar-shares-range: ${band(60)}, ${band(20)}, ${band(10)}, ${responses})`, {}, {timeout: 5000})).length).toBeGreaterThan(0);
  expect(screen.getAllByText(`(report-bar-shares-range: ${band(70)}, ${band(10)}, ${band(20)}, ${responses})`).length).toBeGreaterThan(0);
  // Middles 75, 15 and 25 add up to 115 and are scaled to fill the bar.
  const informedBar = screen.getAllByTitle(`(report-bar-title: ${band(70)}, ${band(10)}, ${band(20)})`)[0]!;
  expect(Number.parseFloat(informedBar.querySelector<HTMLElement>('.p6-bar-agree')!.style.width)).toBeCloseTo(7500 / 115, 3);
  // The shift between rounds is withheld before the final report, and nothing explains it.
  expect(container.querySelector('.report-card-shift')).toBeNull();
  for (const key of ['report-methodology-paired-heading', 'report-methodology-paired-shift', 'report-changed-heading']) {
    expect(container.textContent).not.toContain(`(${key}`);
  }
  // The methodology states the rule for bands, not for whole percentages.
  const methodology = container.querySelector('#methodology')!;
  expect(methodology.textContent).toContain('(conv-preliminary-methodology)');
  expect(methodology.textContent).not.toContain('(report-methodology-disclosure)');
  // The opinion group's position is a band too.
  expect([...container.querySelectorAll('.results-pct')].map((node) => node.textContent)).toEqual([band(80)]);
});

test('under qqx, the published report explains the shift and the flows, and keeps the whole-percent rule', async () => {
  renderAsQqx();
  const {container} = renderReport(reportFixture, 'qqx');

  await screen.findByRole('heading', {name: '(report-methodology-heading)'}, {timeout: 5000});
  const methodology = container.querySelector('#methodology')!;
  for (const key of ['report-methodology-paired-heading', 'report-methodology-paired-shift: 10', 'report-methodology-paired-changed: 5', 'report-methodology-disclosure']) {
    expect(methodology.textContent).toContain(`(${key}`);
  }
  expect(methodology.textContent).not.toContain('(conv-preliminary-methodology)');
});

test('a preview with no informed opinion results yet shows the empty state under the banner', async () => {
  renderReport({...previewFixture, resultsAvailable: false, statements: [], opinionGroups: []});

  expect(await screen.findByRole('note', {}, {timeout: 5000})).toBeVisible();
  expect(screen.getByText(testMessages['report-no-results']!)).toBeVisible();
});

test('the published report carries no preview banner', async () => {
  renderReport();

  expect(await screen.findByRole('heading', {name: 'Methodology'}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByRole('note')).toBeNull();
  expect(document.querySelector('.report-badge--preview')).toBeNull();
});

test('the timeline has a pill per phase that ran, in the server\'s order, with its dates or state (#599, #724)', async () => {
  // Catalogue text unlike the English, so each pill is shown to come from the right key.
  server.use(
    http.get(
      new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
      () => HttpResponse.json({
        ...testMessages,
        'report-process-dates': 'FROM $1 TO $2',
        'report-process-running-since': 'RUNNING SINCE $1',
      }),
    ),
  );

  const {container} = await (async () => {
    const rendered = renderReport();
    await screen.findByRole('list', {name: testMessages['report-timeline-aria']!}, {timeout: 5000});
    return rendered;
  })();

  const pills = [...container.querySelectorAll('.report-step-pill')].map((pill) => [
    pill.querySelector('.report-step-name')?.textContent,
    pill.querySelector('.report-step-dates')?.textContent,
  ]);
  // Featured selection is the organizers' step, and Report has not started: no pills.
  expect(pills).toEqual([
    [testMessages['phase-label-submission'], `FROM ${formatDate('en', '2026-05-02T09:00:00Z')} TO ${formatDate('en', '2026-05-20T09:00:00Z')}`],
    [testMessages['phase-label-argument_mapping'], `RUNNING SINCE ${formatDate('en', '2026-06-01T09:00:00Z')}`],
  ]);
  // Each phase carries its own counts: Explore its participants, Arguments the featured statements.
  const counts = [...container.querySelectorAll('.report-steps > li')].map((step) => step.querySelector('.report-step-counts')?.textContent);
  expect(counts).toEqual(['25 participants', '1 featured statement']);
});

test('a report from a server that sends no phases has no timeline and keeps its sections (#599)', async () => {
  // A new bundle can reach the browser before the backend that sends `phases` restarts.
  const {phases: _omitted, ...older} = reportFixture;
  const {container} = renderReport(older as components['schemas']['ResultsReport']);

  expect(await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000})).toBeVisible();
  expect(container.querySelector('.report-steps')).toBeNull();
});

test('the sections come in their fixed order, without part numbers (#724)', async () => {
  renderReport();

  await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000});
  const order = [...document.querySelectorAll('h2')].map((heading) => heading.textContent);
  const fixed = [testMessages['report-hl-heading'], testMessages['report-responses-heading'], testMessages['report-landscape-heading'], testMessages['report-howto-heading']];
  const found = fixed.map((name) => order.findIndex((heading) => heading!.startsWith(name!)));
  expect(found.every((index) => index >= 0)).toBe(true);
  expect([...found].sort((left, right) => left - right)).toEqual(found);
  // No part numbering.
  expect(order.join(' ')).not.toMatch(/Part [IVX]/);
});

/** The table of the Highlights line on where people split. */
function splitTable(section: HTMLElement) {
  return [...section.querySelectorAll('.report-hl-list > li')]
    .find((item) => item.textContent!.includes('People split most'))!.querySelector('table')!;
}

test('Highlights fill their sentences from the counts and link to Responses (#724)', async () => {
  const first = reportFixture.statements[0]!;
  const tally = (agree: number, pass: number, disagree: number) => ({counts: {agree, pass, disagree, voters: agree + pass + disagree}, percentages: {agree: agree * 5, pass: pass * 5, disagree: disagree * 5}, belowFloor: false});
  const statementAt = (offset: number, text: string, informed: ReturnType<typeof tally>, side: 'for' | 'against' | null) => ({
    ...first, statementId: first.statementId + offset, featuredStatementId: first.featuredStatementId! + offset, statement: text, informed, number: null,
    clearMajority: side && {round: 'informed' as const, side},
  });
  renderReport({...reportFixture, statements: [
    statementAt(0, 'Split wide.', tally(5, 6, 9), null),
    statementAt(1, 'Agreed.', tally(16, 2, 2), 'for'),
    statementAt(2, 'Split narrow.', tally(8, 4, 8), null),
    statementAt(3, 'Agreed too.', tally(14, 4, 2), 'for'),
  ]});

  const heading = await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000});
  const section = heading.closest<HTMLElement>('section')!;
  // Only the agree list holds statements, so its part of the sentence stands alone.
  expect(section).toHaveTextContent('2 statements had a clear majority agree.');
  expect(section).toHaveTextContent('People split most on 2 statements.');
  // Smallest gap between agree and disagree first.
  const split = splitTable(section);
  expect([...split.querySelectorAll('tbody th')].map((cell) => cell.textContent)).toEqual(['Split narrow.', 'Split wide.']);
  // Each highlight points to its section in Responses.
  for (const link of within(section).getAllByRole('link', {name: /details/})) {
    expect(document.getElementById(link.getAttribute('href')!.slice(1))).not.toBeNull();
  }
});

test('the split count, the Highlights list and Responses agree: three shown, then "1 more" (#724)', async () => {
  const first = reportFixture.statements[0]!;
  const tally = (agree: number, pass: number, disagree: number) => ({counts: {agree, pass, disagree, voters: agree + pass + disagree}, percentages: {agree: agree * 5, pass: pass * 5, disagree: disagree * 5}, belowFloor: false});
  const split = ['Split one.', 'Split two.', 'Split three.', 'Split four.'];
  renderReport({...reportFixture, statements: split.map((text, offset) => ({
    ...first, statementId: first.statementId + offset, featuredStatementId: first.featuredStatementId! + offset, statement: text,
    informed: tally(8 - offset, 4, 8 + offset), clearMajority: null, number: null, agreementShift: null,
  }))});

  const heading = await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000});
  const section = heading.closest<HTMLElement>('section')!;
  expect(section).toHaveTextContent('People split most on 4 statements.');
  const table = splitTable(section);
  expect([...table.querySelectorAll('tbody th')].map((cell) => cell.textContent)).toEqual(split.slice(0, 3));
  // The fourth is behind a link to the full list in Responses, which holds all four.
  const more = within(section).getByRole('link', {name: '1 more'});
  expect(more).toHaveAttribute('href', '#report-split');
  const responses = screen.getByRole('heading', {name: testMessages['report-responses-heading']!}).closest<HTMLElement>('section')!;
  expect([...responses.querySelectorAll('#report-split ~ .report-card .report-stmt-text')].map((card) => card.textContent)).toEqual(split);
});

test('with nothing to list, Highlights and Responses say so instead of leaving gaps (#724)', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({...reportFixture, statements: [{...first, clearMajority: null}]});

  const heading = await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000});
  expect(heading.closest('section')).toHaveTextContent(testMessages['report-hl-majority-none']!);
  expect(heading.closest('section')).toHaveTextContent(testMessages['report-hl-split-none']!);
  expect(screen.getByRole('heading', {name: testMessages['report-responses-heading']!}).closest('section')).toHaveTextContent(testMessages['report-hl-majority-none']!);
});

test('Responses show five cards per list and the rest behind "more" (#724)', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({...reportFixture, statements: Array.from({length: 7}, (_, index) => ({
    ...first, statementId: first.statementId + index, featuredStatementId: first.featuredStatementId! + index, statement: `Agreed ${index}.`, clearMajority: {round: 'informed' as const, side: 'for' as const},
  }))});

  const heading = await screen.findByRole('heading', {name: testMessages['report-responses-heading']!}, {timeout: 5000});
  const section = heading.closest<HTMLElement>('section')!;
  const details = section.querySelector('details')!;
  expect(within(details).getByText('2 more')).toBeInTheDocument();
  expect(details.querySelectorAll('.report-card')).toHaveLength(2);
  expect(section.querySelectorAll('.report-card')).toHaveLength(7);
});

function stripTags(html: string) {
  return html.replace(/<[^>]+>/g, '');
}

test('a published Explore-only report omits the informed-round sections', async () => {
  renderReport({
    ...reportFixture,
    participation: {...reportFixture.participation, informedRound: null},
    dataAvailability: {...reportFixture.dataAvailability, informedRound: 'skipped', opinionGroups: false},
    statements: [{...reportFixture.statements[0]!, informed: null, agreementShift: null}],
    opinionGroups: [],
  });

  expect(await screen.findByText(testMessages['report-method-final-explore']!)).toBeVisible();
  expect(screen.getAllByText(reportFixture.statements[0]!.statement).length).toBeGreaterThan(0);
  expect(screen.queryByText(testMessages['report-participation-both']!)).toBeNull();
  expect(screen.queryByText(testMessages['report-methodology-paired-heading']!)).toBeNull();
  expect(document.querySelector('.report-card-shift')).toBeNull();
});

test('without an informed round the cards mark the own Explore response', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({
    ...reportFixture,
    participation: {...reportFixture.participation, informedRound: null},
    dataAvailability: {...reportFixture.dataAvailability, informedRound: 'skipped', opinionGroups: false, personalLens: true},
    statements: [{...first, informed: null, agreementShift: null, personalDelta: null, viewerChoice: 'agree',
      clearMajority: {round: 'initial', side: 'for'}}],
    opinionGroups: [],
  });

  await screen.findAllByText(first.statement);
  const marks = document.querySelectorAll('.report-card .report-own-number');
  expect(marks.length).toBeGreaterThan(0);
});

test('a report without an informed vote lists statements that are not featured (#760)', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({
    ...reportFixture,
    participation: {...reportFixture.participation, informedRound: null},
    dataAvailability: {...reportFixture.dataAvailability, informedRound: 'skipped', opinionGroups: false},
    statements: [
      {...first, informed: null, agreementShift: null, arguments: {for: ['A featured reason.'], against: []}},
      {...first, statementId: first.statementId + 1, featuredStatementId: null, number: first.statementId + 1,
        statement: 'A statement nobody featured.', informed: null, agreementShift: null, arguments: {for: [], against: []}},
    ],
    opinionGroups: [],
  });

  expect((await screen.findAllByText('A statement nobody featured.')).length).toBeGreaterThan(0);
  expect(screen.getAllByText(first.statement).length).toBeGreaterThan(0);
  // The argument map lists only the row that has arguments.
  expect(screen.getByText('A featured reason.')).toBeVisible();
  expect(document.querySelectorAll('.p6-args-panel')).toHaveLength(1);
});

/** A preview before the informed opinion round (#598): Explore tallies and arguments only. */
const exploreOnlyFixture: components['schemas']['ResultsReport'] = {
  ...previewFixture,
  context: {...previewFixture.context, sources: ['submission', 'argument_mapping']},
  participation: {initialRound: 25, informedRound: null, matchedRounds: null},
  dataAvailability: {...previewFixture.dataAvailability, opinionGroups: false, informedRound: 'pending'},
  statements: [{
    ...previewFixture.statements[0]!,
    informed: null,
    number: null, agreementShift: null, clearMajority: null,
    arguments: {for: ['Shared costs are lower.'], against: []},
  }],
  opinionGroups: [],
};

test('a preview before the informed round shows the Explore round and the arguments', async () => {
  renderReport(exploreOnlyFixture);

  expect(await screen.findByRole('heading', {name: new RegExp(`^${testMessages['report-argmap-heading']}`)}, {timeout: 5000})).toBeVisible();
  // The Explore tallies and the participant-written argument reach the page.
  expect(document.querySelector('.report-card .p6-vote-bar')).not.toBeNull();
  expect(screen.getByText('Shared costs are lower.')).toBeVisible();
  expect(document.querySelector('.p6-args-side--pro')).not.toBeNull();
  expect(document.querySelector('.p6-args-side--con')).toBeNull();
  expect(screen.queryByText(testMessages['report-argmap-placeholder']!)).toBeNull();
  // No flows; the sections that need the informed round say it has not happened.
  expect(document.querySelector('.report-flow-card')).toBeNull();
  expect(screen.getAllByText(testMessages['report-informed-pending']!)).toHaveLength(2);
  // The reading guide names the rounds used, not Publish, and the Explore-round method.
  const guide = screen.getByRole('heading', {name: testMessages['report-counting-heading']!}).closest('.output-context')!;
  expect(guide).toHaveTextContent(testMessages['phase-label-submission']!);
  expect(guide).toHaveTextContent(testMessages['phase-label-argument_mapping']!);
  expect(guide).not.toHaveTextContent(testMessages['output-report-phase']!);
  expect(guide).toHaveTextContent(testMessages['report-method-preview-explore']!);
  expect(guide).not.toHaveTextContent(testMessages['report-method-preview']!);
});

// Which method line a preview shows, by the rounds it uses (#598). Markers in place of the
// catalogue's English, so the test checks the key chosen and not its wording.
for (const [name, sources, informed, key] of [
  ['informed round results', ['submission', 'argument_mapping', 'informed_voting'], 'included', 'report-method-preview'],
  ['Explore and arguments, informed round to come', ['submission', 'argument_mapping'], 'pending', 'report-method-preview-explore'],
  ['Explore only while the Arguments phase runs', ['submission'], 'pending', 'report-method-preview-partial'],
  ['Explore and arguments, no informed round in the process', ['submission', 'argument_mapping'], 'skipped', 'report-method-preview-partial'],
  ['Explore only, no informed round in the process', ['submission'], 'skipped', 'report-method-preview-partial'],
] as const) {
  test(`a preview's method line follows its sources: ${name}`, async () => {
    const keys = ['report-method-preview', 'report-method-preview-explore', 'report-method-preview-partial'] as const;
    server.use(http.get(
      new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
      () => HttpResponse.json({...testMessages, ...Object.fromEntries(keys.map((each) => [each, `METHOD ${each}`]))}),
    ));
    renderReport({
      ...exploreOnlyFixture,
      context: {...exploreOnlyFixture.context, sources: [...sources]},
      dataAvailability: {...exploreOnlyFixture.dataAvailability, informedRound: informed},
    });

    const heading = await screen.findByRole('heading', {name: testMessages['report-counting-heading']!}, {timeout: 5000});
    const shown = [...heading.closest('.output-context')!.textContent!.matchAll(/METHOD ([a-z-]+)/g)].map((match) => match[1]);
    expect(shown).toEqual([key]);
  });
}

test('a report whose process has no informed round leaves its sections out', async () => {
  renderReport({...exploreOnlyFixture, dataAvailability: {...exploreOnlyFixture.dataAvailability, informedRound: 'skipped'}});

  expect(await screen.findByRole('heading', {name: new RegExp(`^${testMessages['report-argmap-heading']}`)}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByText(testMessages['report-informed-pending']!)).toBeNull();
  expect(screen.queryByRole('heading', {name: testMessages['report-changed-heading']!})).toBeNull();
  expect(screen.queryByText(testMessages['report-participation-both']!)).toBeNull();
});

test('under qqx, the final report states the same 70% rule as the preliminary view (#699)', async () => {
  renderAsQqx();
  const first = reportFixture.statements[0]!;
  renderReport({...reportFixture, statements: [{...first, clearMajority: {round: 'informed', side: 'for'}}]}, 'qqx');
  // The heading also carries the round symbols, named on hover.
  await screen.findByRole('heading', {name: /^\(report-clear-majority\)/}, {timeout: 5000});

  expect(screen.getByText('(report-clear-majority-rule-banded: 70%)')).toBeVisible();
});

test('a corrected statement shows the correction in its card only, named for screen readers (#600)', async () => {
  renderReport({...reportFixture, statements: [{
    ...reportFixture.statements[0]!,
    statement: 'Regional communities should share infrastructure funding.',
    originalStatement: 'Regional comunities should share infrastructure funding.',
    clearMajority: {round: 'informed', side: 'for'},
  }]}, 'qqx');

  const card = (await screen.findAllByRole('deletion', {}, {timeout: 10_000}))[0]!.closest('.report-card')!;
  expect(card).not.toBeNull();
  expect(within(card as HTMLElement).getByRole('deletion')).toHaveTextContent('(report-corrected-removed) comunities');
  expect(within(card as HTMLElement).getByRole('insertion')).toHaveTextContent('(report-corrected-added) communities');
  expect(within(card as HTMLElement).getByText('(report-corrected-note)')).toBeInTheDocument();
  // Table headings carry the corrected text only.
  for (const heading of document.querySelectorAll('th, caption, option')) {
    expect(heading.querySelector('del, ins')).toBeNull();
  }
  expect(screen.getAllByRole('rowheader', {name: 'Regional communities should share infrastructure funding.'}).length).toBeGreaterThan(0);
  expect(screen.getByText('(report-howto-corrected)')).toBeInTheDocument();
});

test('a corrected statement\'s number carries the letter a; an uncorrected one does not (#600)', async () => {
  const first = reportFixture.statements[0]!;
  renderReport({...reportFixture, statements: [
    {...first, statement: 'Regional communities should share infrastructure funding.',
      originalStatement: 'Regional comunities should share infrastructure funding.', clearMajority: {round: 'informed', side: 'for'}},
    {...first, statementId: first.statementId + 1, featuredStatementId: first.featuredStatementId! + 1, number: 15, statement: 'Another statement.', originalStatement: null,
      clearMajority: {round: 'informed', side: 'for'}},
  ]}, 'qqx');

  // Polis ids 14 and 15 are shown as 15 and 16: people count statements from 1 (Q58b).
  await screen.findAllByText('(report-statement-number: 15a)', {}, {timeout: 10_000});
  const numbers = new Set([...document.querySelectorAll('.report-num')].map((pill) => pill.textContent));
  expect(numbers).toContain('(report-statement-number: 15a)');
  expect(numbers).toContain('(report-statement-number: 16)');
  expect(numbers).not.toContain('(report-statement-number: 16a)');
  expect(numbers).not.toContain('(report-statement-number: 15)');
});

test('an uncorrected statement is shown as plain text, without the correction lines', async () => {
  renderReport({...reportFixture, statements: [{...reportFixture.statements[0]!, clearMajority: {round: 'informed', side: 'for'}}]}, 'qqx');

  await screen.findAllByText('Regional communities should share infrastructure funding.', {}, {timeout: 10_000});
  expect(screen.queryByRole('deletion')).toBeNull();
  expect(screen.queryByText('(report-corrected-note)')).toBeNull();
  expect(screen.queryByText('(report-howto-corrected)')).toBeNull();
});

test('a statement whose original differs only in spacing is not shown as corrected', async () => {
  renderReport({...reportFixture, statements: [{
    ...reportFixture.statements[0]!,
    originalStatement: 'Regional communities  should share infrastructure funding. ',
    clearMajority: {round: 'informed', side: 'for'},
  }]}, 'qqx');

  await screen.findAllByText('Regional communities should share infrastructure funding.', {}, {timeout: 10_000});
  expect(screen.queryByText('(report-corrected-note)')).toBeNull();
});

test('the Highlights key shows a chip only for the rounds Highlights draws on', async () => {
  // The process ran Explore and Arguments, but only the Explore round has figures.
  const {container} = renderReport(exploreOnlyFixture);

  await screen.findByRole('heading', {name: testMessages['report-hl-heading']!}, {timeout: 5000});
  const chips = [...container.querySelectorAll('.report-hl-key .report-phase-chip')].map((chip) => chip.textContent);
  expect(chips).toEqual([testMessages['phase-label-submission']]);
});

test('the response minimum and results stay visible while the examples and methodology open independently', async () => {
  renderAsQqx();
  renderReport({...reportFixture, dataAvailability: {...reportFixture.dataAvailability, responseFloor: 12}}, 'qqx');
  expect(await screen.findByText('(report-response-floor: 12)')).toBeVisible();
  expect(screen.getByRole('heading', {name: '(report-hl-heading)'})).toBeVisible();
  expect(screen.getByText('(report-legend-heading)')).toBeVisible();
  expect(screen.getByText('(report-participation-heading)')).toBeVisible();
  const examples = screen.getByText('(report-examples-heading)').closest('summary')!;
  const method = screen.getByText('(report-methodology-heading)').closest('summary')!;
  const card = screen.getByText('(report-example-card-body)');
  const sources = screen.getByText('(report-methodology-aggregate-sources)');
  expect(card).not.toBeVisible();
  expect(sources).not.toBeVisible();
  fireEvent.click(examples);
  expect(card).toBeVisible();
  expect(sources).not.toBeVisible();
  fireEvent.click(method);
  expect(sources).toBeVisible();
  fireEvent.click(examples);
  expect(card).not.toBeVisible();
  expect(sources).toBeVisible();
});

test('saved HTML and browser printing open all explanations and preserve the reader’s choices', async () => {
  renderReport();
  const reading = (await screen.findByText(testMessages['report-examples-heading']!)).closest('details')!;
  const method = document.querySelector<HTMLDetailsElement>('#methodology')!;
  reading.open = true;
  const root = document.querySelector<HTMLElement>('.report-page')!;
  const html = reportHtml(root, {title: reportFixture.title, note: 'Source'});
  const saved = new DOMParser().parseFromString(html, 'text/html');
  expect(saved.querySelectorAll('details.report-explanation[open]')).toHaveLength(2);
  expect(saved.querySelector('#methodology')!.textContent).toContain(testMessages['report-methodology-disclosure']!);
  expect(saved.querySelector('.report-example')!.textContent).toContain(testMessages['report-example-card-body']!);
  expect(method.open).toBe(false);
  const browser = globalThis as unknown as Window;
  fireEvent(browser, new Event('beforeprint'));
  fireEvent(browser, new Event('beforeprint'));
  expect(method.open).toBe(true);
  expect(reading.open).toBe(true);
  fireEvent(browser, new Event('afterprint'));
  expect(method.open).toBe(false);
  expect(reading.open).toBe(true);
});

test('the argument export preserves published rank and excludes previews, metadata and votes', async () => {
  const row = reportFixture.statements[0]!;
  const args = {for: ['First', 'Second'], against: ['Alternative']};
  const report = {...reportFixture, statements: [{...row, arguments: args}]};
  expect(publishedArguments(report)).toEqual([{statement: row.statement, ...args}]);
  expect(publishedArguments(exploreOnlyFixture)).toEqual([]);
  expect(publishedArguments({...report, notPublished: true})).toEqual([]);
  renderReport(report);
  expect(await screen.findByRole('button', {name: 'Download argument map (JSON)'})).toBeVisible();
});

test('a beta of Arguments shows numbers from the floor, whose a reason is, and that it was a trial', async () => {
  const row = reportFixture.statements[0]!;
  const detail = (ticks: number | null, byOrganizers = false, few = false) => ({ticks, few, byOrganizers});
  const beta = {...reportFixture, argumentsVersion: 'beta' as const, statements: [
    {...row, arguments: {for: ['R1', 'R2', 'R3', 'R4'], against: []},
      argumentDetails: {tickedBy: 40, for: [detail(31, true), detail(9), detail(5), detail(null, false, true)], against: []}},
    {...row, statementId: 77, arguments: {for: [], against: ['R5']},
      argumentDetails: {tickedBy: null, for: [], against: [detail(null)]}},
  ]};
  const {unmount} = renderReport(beta);
  expect(await screen.findByText(testMessages['report-reasons-trial']!, {}, {timeout: 5000})).toBeVisible();
  expect(screen.getByText(testMessages['report-reasons-intro']!)).toBeVisible();
  const line = (text: string) => screen.getByText(text, {selector: 'bdi'}).closest('.p6-arg-item')!;
  expect(line('R1')).toHaveTextContent(`R1 · ticked by 31 people · ${testMessages['report-families-seed']}`);
  expect(line('R2').textContent).toBe('R2 · ticked by 9 people');
  expect(line('R4').closest('details')).not.toBeNull();
  expect(line('R4')).toHaveTextContent('ticked by fewer than 5 people');
  expect(line('R5').textContent).toBe('R5');
  expect(screen.getByText(/^40 people ticked/)).toBeVisible();
  expect(screen.getByText(/^Fewer than 10 people ticked/)).toBeVisible();
  unmount();

  // A report without the new fields, such as every stored one, reads as it did.
  renderReport({...reportFixture, statements: [{...row, arguments: {for: ['R1'], against: []}}]});
  expect(await screen.findByText(testMessages['report-arguments-intro']!, {}, {timeout: 5000})).toBeVisible();
  expect(screen.queryByText(testMessages['report-reasons-trial']!)).toBeNull();
  expect(screen.getByText('R1').textContent).toBe('R1');
});
