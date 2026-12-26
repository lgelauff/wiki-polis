import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

function renderRoute(route: string) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[route]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test('renders the legacy conversation record from the typed about contract', async () => {
  renderRoute('/app/conversations/community-strategy/about');

  expect(await screen.findByRole('heading', {name: 'About Community strategy'})).toBeVisible();
  expect(screen.getByText('Shape the next chapter together.')).toBeVisible();
  expect(screen.getByText('quiet-otter')).toBeVisible();
  expect(screen.getByText('2 new statements suggested')).toBeVisible();
  // Output names come from the catalogue by key ("report"), not from the payload's label.
  const outputs = [...document.querySelectorAll('.landing-section li')].map((node) => node.textContent);
  expect(outputs).toContain('Report — pending');
  expect(screen.getByRole('link', {name: 'Moderation log (1)'})).toHaveAttribute(
    'href', '/c/community-strategy/moderation-log',
  );
});

test('renders the public moderation accountability table', async () => {
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');

  expect(await screen.findByRole('heading', {name: 'Moderation log — Community strategy'})).toBeVisible();
  expect(screen.getByRole('columnheader', {name: 'Pseudonym'})).toBeVisible();
  // Catches the timestamp shown as the server's raw UTC string instead of a date in the
  // reader's language (en formats as en-GB; vite.config.ts pins the test timezone to UTC),
  // and the machine-readable value dropping out of the <time> element.
  const when = [...document.querySelectorAll('tbody tr td:first-child time')];
  expect(when.map((node) => [node.getAttribute('datetime'), node.textContent])).toEqual([
    ['2026-08-14T09:30:00Z', '14 Aug 2026, 09:30 UTC'],
    ['2026-08-13T08:15:00Z', '13 Aug 2026, 08:15 UTC'],
  ]);
  expect(screen.getByText('quiet-otter')).toBeVisible();
  expect(screen.getByText('patient-fox')).toBeVisible();
});

test('renders the exact argument-map output content and navigation', async () => {
  renderRoute('/app/parity/conversations/community-strategy/outputs/argument-map');

  expect(await screen.findByRole('heading', {name: 'Argument map'})).toBeVisible();
  expect(screen.getByRole('heading', {name: 'How to read this output'})).toBeVisible();
  expect(screen.getByRole('heading', {name: 'Featured statements and arguments'})).toBeVisible();
  expect(screen.getByRole('link', {name: /Open the Arguments tab/})).toHaveAttribute(
    'href', '/c/community-strategy#tab-arguments',
  );
  // Catches the page keeping the default "Proto" tab title, which names neither the output nor
  // the consultation, and the breadcrumb losing its labelled navigation landmark.
  expect(document.title).toBe('Argument map — Community strategy — Proto');
  expect(screen.getByRole('navigation', {name: 'Conversation context'})).toHaveTextContent('Community strategy/Argument map');
});

test('renders the pending output state from the typed contract', async () => {
  renderRoute('/app/parity/conversations/community-strategy/outputs/initial-clustering');

  // The status is a lowercase message; the capital letter comes from CSS on .output-status-value.
  expect(await screen.findByText('provisional · pending', {selector: '.output-status-value'})).toBeVisible();
  expect(screen.getByText(testMessages['output-initial-clustering-pending']!)).toBeVisible();
  expect(screen.queryByText('Shared maintenance matters.')).not.toBeInTheDocument();
});

const url = (path: string) => new URL(path, globalThis.location.origin).toString();

test('under qqx, the About page carries no English but the consultation and the pseudonym', async () => {
  server.use(http.get(url('/api/v1/conversations/community-strategy/about'), () => HttpResponse.json({data: {
    conversationId: 7, slug: 'community-strategy', title: 'Community strategy', space: 'real',
    descriptionHtml: null, outroHtml: null, status: 'paused',
    phases: [{key: 'submission', label: 'SERVER ENGLISH'}, {key: 'argument_mapping', label: 'SERVER ENGLISH'}],
    scheduledTransition: {at: '2026-10-01T12:00:00Z', target: 'informed_voting', targetLabel: 'SERVER ENGLISH'},
    pseudonym: 'quiet-otter',
    statistics: {participants: null, statementVotes: null, statements: 1, arguments: 0, argumentContributors: 1},
    personal: {statementsSuggested: 1, statementVotes: null, statementVotesAvailable: false, argumentsAdded: 1, argumentsRated: 0},
    outputs: [
      {key: 'report', label: 'SERVER ENGLISH', status: 'final', symbol: 'report', tooltip: 'SERVER ENGLISH', pending: 'SERVER ENGLISH', ready: false, href: null},
      {key: 'argument-map', label: 'SERVER ENGLISH', status: 'provisional', symbol: 'argument-map', tooltip: 'SERVER ENGLISH', pending: 'SERVER ENGLISH', ready: true, href: '/c/community-strategy/outputs/argument-map'},
    ],
    moderation: {eventCount: 0, href: '/c/community-strategy/moderation-log'},
    capabilities: {participate: true, moderate: false},
    links: {self: '/api/v1/conversations/community-strategy/about', conversation: '/c/community-strategy'},
  }})));
  renderAsQqx();
  renderRoute('/app/conversations/community-strategy/about');
  await screen.findByRole('heading', {name: '(about-heading: Community strategy)'});

  // Catches hardcoded copy and any server label (phase, output, scheduled phase) rendered
  // as sent: the fixture's labels are all "SERVER ENGLISH", so one reaching the page shows.
  const page = document.querySelector('.container');
  expect(untranslatedCopy([page], ['Community strategy', 'quiet-otter', '1 Oct 2026, 12:00 UTC'])).toEqual([]);
  expect(document.title).toBe('(about-doc-title: Community strategy)');
});

test('the About page maps the scheduled phase and output names from their identifiers', async () => {
  const response = await fetch(url('/api/v1/conversations/community-strategy/about'));
  const {data} = await response.json() as {data: Record<string, unknown>};
  server.use(http.get(url('/api/v1/conversations/community-strategy/about'), () => HttpResponse.json({data: {
    ...data,
    phases: [{key: 'submission', label: 'SERVER PHASE'}],
    scheduledTransition: {at: '2026-10-01T12:00:00Z', target: 'informed_voting', targetLabel: 'SERVER PHASE'},
    statistics: {participants: null, statementVotes: 1, statements: 2, arguments: 3, argumentContributors: 4},
    outputs: [{key: 'report', label: 'SERVER OUTPUT', status: 'final', symbol: 'report', tooltip: '', pending: '', ready: false, href: null}],
  }})));
  renderRoute('/app/conversations/community-strategy/about');
  await screen.findByRole('heading', {name: 'About Community strategy'});

  // Catches the payload's English labels reaching the page: every label in this fixture is a
  // marker the catalogue does not contain.
  expect(document.body.textContent).not.toContain('SERVER');
  const next = document.querySelector('time[datetime="2026-10-01T12:00:00Z"]')!.closest('p')!;
  expect(next).toHaveTextContent('Next: Informed opinion on 1 Oct 2026, 12:00 UTC.');
  const current = screen.getByText(/^Current phase:/).closest('p')!;
  expect(current).toHaveTextContent('Current phase: Explore');
  expect(current.querySelector('.phase-symbol--explore')).toHaveAttribute('aria-hidden', 'true');
  const outputs = [...document.querySelectorAll('.landing-section li')].map((node) => node.textContent);
  expect(outputs.at(-1)).toBe('Report — pending');
  // An unknown statistic shows a dash, announced as "unknown", with its unit in the plural.
  expect(document.querySelector('.stat-row > span')!.textContent).toBe('—unknownparticipants');
});

test.each([true, false])('the initial output explains the refusal from each endpoint (joined %s)', async (joined) => {
  const conflict = () => HttpResponse.json({error: {code: 'conflict'}}, {status: 409});
  server.use(
    http.get(url('/api/v1/conversations/:slug/outputs/:outputKey'), () => joined ? HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy',
      output: {key: 'initial-clustering', status: 'provisional', ready: true},
    }}) : conflict()),
    http.get(url('/api/v1/conversations/community-strategy/intermediate-results'), conflict),
  );
  renderRoute('/app/parity/conversations/community-strategy/outputs/initial-clustering');
  const message = joined ? testMessages['conv-results-unavailable'] : testMessages['results-join-required'];
  expect(await screen.findByText(message!)).toBeVisible();
  expect(screen.queryByText(testMessages['results-not-open']!)).not.toBeInTheDocument();
});

test('the ready initial output shares the joined results and contrasts representative responses', async () => {
  const statement = 'Use a shared budget';
  server.use(
    http.get(url('/api/v1/conversations/:slug/outputs/:outputKey'), () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy',
      output: {key: 'initial-clustering', status: 'provisional', ready: true},
    }})),
    http.get(url('/api/v1/conversations/community-strategy/intermediate-results'), () => HttpResponse.json({data: {
      state: 'ready', smallSample: false, participantCount: {lower: 25, upper: 29},
      consensus: [{choice: 'agree', statement: 'Hold an annual meeting', percentage: {lower: 90, upper: 100}}],
      breakingPoints: [{statement, agreeGroup: 2, disagreeGroup: 1}],
      groups: [
        {label: 'A', positions: [{statement, choice: 'disagree', percentage: {lower: 60, upper: 70}}]},
        {label: 'B', positions: [{statement, choice: 'agree', percentage: {lower: 80, upper: 90}}]},
      ],
    }})),
  );
  renderRoute('/app/parity/conversations/community-strategy/outputs/initial-clustering');
  expect(await screen.findByRole('heading', {name: /Consensus and breaking points/})).toBeVisible();
  expect(screen.getByText(/Hold an annual meeting/)).toBeVisible();
  expect(screen.getByText('For “Use a shared budget”, Polis highlighted agreement in Group 2 and disagreement in Group 1.')).toBeVisible();
  const profiles = document.querySelectorAll('.results-group-heading + .results-text');
  expect(profiles[0]).toHaveTextContent(/Use a shared budget.*60%.*70%.*disagree/);
  expect(profiles[1]).toHaveTextContent(/Use a shared budget.*80%.*90%.*agree/);
});

test('the output page maps its phase and status from identifiers', async () => {
  server.use(
    http.get(url('/api/v1/conversations/:slug/outputs/:outputKey'), () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy',
      output: {key: 'initial-clustering', label: 'SERVER LABEL', phase: 'SERVER PHASE', status: 'provisional', ready: false, method: 'SERVER METHOD', pending: 'SERVER PENDING'},
      links: {self: '', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
    }})),
    // The status identifier and its English are the same word, so the catalogue value is
    // changed here to tell a mapped status from the raw one.
    http.get(url('/api/v1/i18n/:locale'), () => HttpResponse.json({...testMessages, 'output-status-provisional': 'provisional-from-catalogue'})),
  );
  renderRoute('/app/parity/conversations/community-strategy/outputs/initial-clustering');
  await screen.findByRole('heading', {name: 'Initial clustering'});

  // Catches the payload's phase, method or status reaching the eyebrow or the reading guide.
  expect(document.body.textContent).not.toContain('SERVER');
  expect(document.querySelector('.output-page-header .results-label')).toHaveTextContent('Explore output');
  expect(document.querySelector('.output-status-value')).toHaveTextContent('provisional-from-catalogue · pending');
});

test('the About page pluralises each statistic by its own number', async () => {
  const response = await fetch(url('/api/v1/conversations/community-strategy/about'));
  const {data} = await response.json() as {data: {statistics: Record<string, number>}};
  server.use(http.get(url('/api/v1/conversations/community-strategy/about'), () => HttpResponse.json({data: {
    ...data, statistics: {...data.statistics, arguments: 1, argumentContributors: 1},
  }})));
  renderRoute('/app/conversations/community-strategy/about');
  await screen.findByRole('heading', {name: 'About Community strategy'});

  // Catches a unit that ignores its count: each label must agree with the number above it,
  // and 1 takes the singular.
  const stats = [...document.querySelectorAll('.stat-row > span')].map((node) => node.textContent);
  expect(stats).toEqual(['24participants', '312statement responses', '42statements', '1argument', '1argument contributor']);
  expect(screen.getByText('1 argument added')).toBeVisible();
  expect(screen.getByText('3 arguments rated')).toBeVisible();
});

test('before close, the argument contributors show as a range with a general plural unit', async () => {
  const response = await fetch(url('/api/v1/conversations/community-strategy/about'));
  const {data} = await response.json() as {data: {statistics: Record<string, unknown>}};
  server.use(http.get(url('/api/v1/conversations/community-strategy/about'), () => HttpResponse.json({data: {
    ...data, statistics: {...data.statistics, argumentContributors: {lower: 5, upper: 9}},
  }})));
  renderAsQqx();
  renderRoute('/app/conversations/community-strategy/about');
  await screen.findByRole('heading', {name: '(about-heading: Community strategy)'});

  // Catches a range rendered as an object or a number, and a unit pluralised by a bound of
  // the range: the range uses the shared range message and the unit takes the general plural.
  const stats = [...document.querySelectorAll('.stat-row > span')].map((node) => node.textContent);
  expect(stats.at(-1)).toBe('(results-count-range: 5, 9)(about-stat-argument-contributors: 100)');
});

test('under qqx, the moderation log carries no English but pseudonyms and moderators', async () => {
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches the action and scope values ("Banned", "conversation") reaching the table as the
  // server sends them. The allowed content is the fixture's data: title, pseudonyms, moderator
  // usernames, and the two timestamps as the en-GB date format writes them.
  expect(untranslatedCopy([document.querySelector('.container')], [
    'Community strategy', 'quiet-otter', 'patient-fox', 'adminuser', 'mod-kestrel', '14 Aug 2026, 09:30 UTC', '13 Aug 2026, 08:15 UTC',
  ])).toEqual([]);
});

function moderationLogWithUnnamedRows() {
  server.use(http.get(url('/api/v1/conversations/community-strategy/moderation-log'), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy',
    anonymized: false,
    events: [
      {occurredAt: '2026-08-14T09:30:00Z', action: 'Banned', pseudonym: null, statementId: null, statementText: null, statementCount: null, scope: 'conversation', actor: null, actorKind: null},
      {occurredAt: '2026-08-13T08:15:00Z', action: 'Banned', pseudonym: 'quiet-otter', statementId: null, statementText: null, statementCount: null, scope: 'conversation', actor: null, actorKind: 'site_admin'},
    ],
    links: {self: '/api/v1/conversations/community-strategy/moderation-log', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
}

test('under qqx, the moderation log names an unknown participant or moderator from the catalogue', async () => {
  moderationLogWithUnnamedRows();
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches a null name rendering as an empty cell, or the server's old English fallback.
  const [unknown] = [...document.querySelectorAll('tbody tr')];
  expect([unknown?.children[2]?.textContent, unknown?.lastElementChild?.textContent]).toEqual(
    ['(modlog-unknown)', '(modlog-unknown)'],
  );
});

test('under qqx, the moderation log names a site administrator without an account from the catalogue', async () => {
  moderationLogWithUnnamedRows();
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches a ban by an env-listed admin, who has no username, shown as an unknown moderator.
  const siteAdmin = [...document.querySelectorAll('tbody tr')][1];
  expect(siteAdmin?.lastElementChild?.textContent).toBe('(modlog-actor-site-admin)');
});

test('a closed moderation log shows no times or pseudonyms, only a participant column', async () => {
  server.use(http.get(url('/api/v1/conversations/community-strategy/moderation-log'), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy',
    anonymized: true,
    events: [
      {occurredAt: null, action: 'Unbanned', pseudonym: null, statementId: null, statementText: null, statementCount: null, scope: 'conversation', actor: 'mod-kestrel', actorKind: null},
      {occurredAt: null, action: 'Banned', pseudonym: null, statementId: null, statementText: null, statementCount: null, scope: 'conversation', actor: 'mod-kestrel', actorKind: null},
    ],
    links: {self: '/api/v1/conversations/community-strategy/moderation-log', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches the redacted log still rendering a "when" column, a time, or a pseudonym column
  // after close: the order of events and the moderator stay, who and when do not.
  expect(document.querySelector('time')).toBeNull();
  expect(screen.getAllByRole('columnheader').map((node) => node.textContent)).toEqual([
    '(modlog-th-action)', '(modlog-th-participant)', '(modlog-th-statement-number)', '(modlog-th-statement)', '(modlog-th-scope)', '(modlog-th-moderator)',
  ]);
  const rows = [...document.querySelectorAll('tbody tr')].map((row) => [...row.children].map((cell) => cell.textContent));
  expect(rows).toEqual([
    ['(modlog-action-unbanned)', '(modlog-participant)', '', '', '(modlog-scope-conversation)', 'mod-kestrel'],
    ['(modlog-action-banned)', '(modlog-participant)', '', '', '(modlog-scope-conversation)', 'mod-kestrel'],
  ]);
});

test('the moderation log names each action from the catalogue', async () => {
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: 'Moderation log — Community strategy'});

  // Catches the two actions being mapped the wrong way round.
  const rows = [...document.querySelectorAll('tbody tr')].map((row) => [row.children[1]?.textContent, row.children[2]?.textContent]);
  expect(rows).toEqual([['Banned', 'quiet-otter'], ['Unbanned', 'patient-fox']]);
});

test.each(['initial-clustering', 'argument-map', 'preliminary-results', 'report', 'dataset'])(
  'under qqx, the %s output page carries no English', async (key) => {
    renderAsQqx();
    renderRoute(`/app/parity/conversations/community-strategy/outputs/${key}`);
    await screen.findByRole('heading', {name: /\(output-.*-label\)/});

    // Catches hardcoded copy and the payload's English phase, method, status or pending text.
    expect(untranslatedCopy([document.querySelector('.container')], ['Community strategy'])).toEqual([]);
    // Catches an English tab title, or one naming the output from the payload's label.
    expect(document.title).toBe(`(output-doc-title: (output-${key}-label), Community strategy)`);
  },
);

function moderationLogWithStatementRows(anonymized: boolean) {
  server.use(http.get(url('/api/v1/conversations/community-strategy/moderation-log'), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy',
    anonymized,
    events: [
      {occurredAt: anonymized ? null : '2026-08-14T09:30:00Z', action: 'StatementRejected', pseudonym: null, statementId: 12, statementText: null, statementCount: null, scope: 'conversation', actor: 'mod-kestrel', actorKind: null},
      {occurredAt: anonymized ? null : '2026-08-13T08:15:00Z', action: 'StatementApproved', pseudonym: null, statementId: 11, statementText: 'Shorter meetings.', statementCount: null, scope: 'conversation', actor: 'mod-kestrel', actorKind: null},
      {occurredAt: anonymized ? null : '2026-08-12T08:15:00Z', action: 'StatementsApprovedBySetting', pseudonym: null, statementId: null, statementText: null, statementCount: 3, scope: 'conversation', actor: 'adminuser', actorKind: null},
    ],
    links: {self: '/api/v1/conversations/community-strategy/moderation-log', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
}

test('a statement row names the statement and the moderator, and no participant', async () => {
  moderationLogWithStatementRows(false);
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches a statement row falling into the participant cell as "unknown", which would
  // read as a participant whose name is withheld rather than as no participant at all;
  // and the number in its own column, the text beside it only where it may be shown, and
  // otherwise a note that it is not shown rather than a blank cell.
  const rows = [...document.querySelectorAll('tbody tr')].map((row) => [...row.children].slice(1).map((cell) => cell.textContent));
  expect(rows).toEqual([
    ['(modlog-action-statement-rejected)', '', '13', '(modlog-statement-text-hidden)', '(modlog-scope-conversation)', 'mod-kestrel'],
    ['(modlog-action-statement-approved)', '', '12', 'Shorter meetings.', '(modlog-scope-conversation)', 'mod-kestrel'],
    ['(modlog-action-setting-approved)', '', '', '(modlog-statement-count: 3)', '(modlog-scope-conversation)', 'adminuser'],
  ]);
});

test('a correction row shows its text, or a blank cell, never "not shown"', async () => {
  server.use(http.get(url('/api/v1/conversations/community-strategy/moderation-log'), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy',
    anonymized: false,
    events: [
      {occurredAt: '2026-08-14T09:30:00Z', action: 'StatementCorrected', pseudonym: null, statementId: 12, statementText: 'Fewer meetings.', statementCount: null, scope: 'conversation', actor: 'org-wren', actorKind: null},
      {occurredAt: '2026-08-13T08:15:00Z', action: 'StatementCorrected', pseudonym: null, statementId: 11, statementText: null, statementCount: null, scope: 'conversation', actor: 'org-wren', actorKind: null},
    ],
    links: {self: '/api/v1/conversations/community-strategy/moderation-log', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  // Catches a correction row of a featured (approved) statement saying its text is hidden.
  const cells = [...document.querySelectorAll('tbody tr')].map((row) => row.children[4]?.textContent);
  expect(cells).toEqual(['Fewer meetings.', '']);
});

test('after close a statement row still shows no participant', async () => {
  moderationLogWithStatementRows(true);
  renderAsQqx();
  renderRoute('/app/parity/conversations/community-strategy/moderation-log');
  await screen.findByRole('heading', {name: '(modlog-heading: Community strategy)'});

  expect(document.querySelector('time')).toBeNull();
  const cells = [...document.querySelectorAll('tbody tr')].map((row) => row.children[1]?.textContent);
  expect(cells).toEqual(['', '', '']);
});

test('the short log address shows arguments without identifying their authors', async () => {
  const event = {occurredAt: null, pseudonym: null, statementId: null, statementText: null,
    statementCount: null, scope: 'conversation', actor: 'mod-kestrel', actorKind: null};
  server.use(http.get(url('/api/v1/conversations/community-strategy/moderation-log'), () => HttpResponse.json({data: {
    slug: 'community-strategy', title: 'Community strategy', anonymized: true,
    events: [
      {...event, action: 'ArgumentHidden', argumentId: 7, argumentText: null},
      {...event, action: 'ArgumentRestored', argumentId: 6, argumentText: 'Saves time.'},
    ],
    links: {self: '/api/v1/conversations/community-strategy/moderation-log', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
  }})));
  renderRoute('/c/community-strategy/log');
  await screen.findByText('Argument restored');
  const rows = [...document.querySelectorAll('tbody tr')].map((row) => [...row.children].map((cell) => cell.textContent));
  expect(rows).toEqual([
    ['Argument hidden', '', '7', 'text not shown', 'consultation', 'mod-kestrel'],
    ['Argument restored', '', '6', 'Saves time.', 'consultation', 'mod-kestrel'],
  ]);
});

test('the argument output shows ranked text and a download once the rating round ends', async () => {
  server.use(http.get(new URL('/api/v1/conversations/community-strategy/outputs/argument-map', location.origin).toString(),
    () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy',
      output: {
        key: 'argument-map', label: 'Argument map', phase: 'Arguments', status: 'provisional', ready: true,
        method: 'Support', pending: 'Pending',
        argumentMap: [{statement: 'An idea', for: ['Highest support', 'Other point'], against: ['Cost']}],
      },
      links: {self: '/output', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
    }})));
  renderRoute('/app/parity/conversations/community-strategy/outputs/argument-map');
  expect(await screen.findByRole('heading', {name: 'An idea'})).toBeVisible();
  expect([...document.querySelectorAll('.report-section li')].map((row) => row.textContent))
    .toEqual(['Highest support', 'Other point', 'Cost']);
  expect(screen.getByRole('button', {name: 'Download argument map (JSON)'})).toBeVisible();
  expect(screen.queryByRole('link', {name: /Open the Arguments tab/})).toBeNull();
});
