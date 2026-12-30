import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminArgumentsPage, possibleDuplicates} from './admin-arguments-page';
import {AdminParticipantsPage} from './admin-participants-page';
import {AdminStatementsPage} from './admin-statements-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';

type Statement = components['schemas']['AdminStatement'];
type Workspace = components['schemas']['AdminStatementWorkspace'];

const STATEMENTS_URL = new URL(
  '/api/v1/admin/conversations/7/statements', globalThis.location.origin,
).toString();

function statement(id: number, overrides: Partial<Statement> = {}): Statement {
  return {
    id, text: `Statement number ${id}.`, moderation: 'approved', seed: false, meta: false, hasResponses: false, featured: false,
    votes: {agree: 1, pass: 0, disagree: 0}, provenance: null, ...overrides,
  };
}

function serveWorkspace(statements: Workspace['statements'], available = true, seedingAllowed = true) {
  const payload: Workspace = {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    statements,
    moderationPolicy: {mode: 'moderate', newStatements: 'pending', available: true},
    dataAvailability: {statements: available},
    seeding: {allowed: seedingAllowed, lockReason: seedingAllowed ? null : 'Statement submission is closed.',
      maxStatementsPerImport: 20, maxCharactersPerStatement: 280},
    capabilities: {moderate: true, seed: true},
    links: {self: STATEMENTS_URL, lifecycle: '/admin/conversations/7'},
  };
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: payload})));
}

function renderContent(element: React.ReactNode, path: string) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">{element}</MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function page() {
  return within(screen.getByRole('main'));
}

/** The one-row list, not the page's other lists (the how-to bullets are still here). */
function list() {
  return within(document.querySelector('.admin-rows') as HTMLElement);
}

const csrf = 'test-csrf-token';

test('the Content section is Statements, Arguments and Participants, each marked in the strip', async () => {
  serveWorkspace({pending: [], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  // The h1 names the section; the strip's current tab names the page, so no heading
  // repeats it.
  expect(await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Statements'})).toBeNull();
  const strip = screen.getByRole('navigation', {name: 'Content'});
  expect(within(strip).getAllByRole('link').map((link) => link.textContent))
    .toEqual(['Statements', 'Arguments', 'Participants']);
  expect(within(strip).getAllByRole('link').map((link) => link.getAttribute('href')))
    .toEqual([
      '/admin/conversations/7/content/statements',
      '/admin/conversations/7/content/arguments',
      '/admin/conversations/7/content/participants',
    ]);
  expect(within(strip).getByRole('link', {name: 'Statements'}))
    .toHaveAttribute('aria-current', 'page');
});

test('the statement list opens on the approved ones, most responses first', async () => {
  serveWorkspace({
    pending: [statement(20, {moderation: 'pending', votes: {agree: 99, pass: 0, disagree: 0}})],
    approved: [
      statement(11, {votes: {agree: 2, pass: 1, disagree: 1}}),
      statement(12, {votes: {agree: 8, pass: 2, disagree: 1}, featured: true}),
      statement(13, {votes: {agree: 0, pass: 0, disagree: 0}}),
    ],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  // The state switch defaults to approved here, not to what is waiting: that is the
  // Moderation queue's default.
  expect(screen.getByRole('button', {name: 'Show approved 3'})).toHaveAttribute('aria-pressed', 'true');
  // Each position of the switch carries its count, in its accessible name too.
  expect(screen.getByRole('button', {name: 'Show unmoderated 1'})).toBeVisible();
  expect(screen.getByRole('button', {name: 'Show hidden'})).toBeVisible();
  expect(screen.getByRole('combobox', {name: 'Sort'})).toHaveValue('most-responses');
  expect(screen.getByRole('option', {name: 'Most responses', selected: true})).toBeInTheDocument();
  const rows = list().getAllByRole('listitem')
    .map((row) => row.querySelector('.admin-row__text')?.textContent ?? '');
  expect(rows[0]).toContain('Statement number 12');
  expect(rows[2]).toContain('Statement number 13');
  // A featured statement is starred, the star explains itself, and a waiting one is not in
  // this list at all.
  expect(rows[0]).toContain('★');
  expect(rows[0]).toContain('Featured statement');
  expect(list().getAllByRole('listitem')[0]!.querySelector('[title="Featured statement"]'))
    .toHaveTextContent('★');
  expect(page().queryByText(/Statement number 20/)).toBeNull();
});

test('a statement row carries its votes, muted, and where it came from', async () => {
  serveWorkspace({
    pending: [],
    approved: [statement(14, {text: 'A corrected wording.', provenance: {
      derivedFromId: 11, scores: [{model: 'sim', value: 1}],
    }, votes: {agree: 12, pass: 3, disagree: 5}})],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  const row = list().getByRole('listitem');
  expect(row).toHaveTextContent('A corrected wording.');
  expect(row.querySelector('.admin-row__counts')).toHaveTextContent('A 12 · P 3 · D 5');
  // The source is not in this list, so there is nothing to jump to: text, not a link.
  expect(within(row).queryByRole('link')).toBeNull();
  const source = row.querySelector('.admin-row__source')!;
  expect(source).toHaveTextContent('derived from statement 12');
  expect(source).toHaveTextContent('↳ #12 · sim 1.00');
  expect(source).toHaveAttribute('title',
    'Derived from statement #12. Similarity 1.00 = identical. sim 1.00.');
});

test('"↳ #N" jumps to the source row when the source is in the list', async () => {
  serveWorkspace({
    pending: [],
    approved: [
      statement(11, {text: 'The original wording.'}),
      statement(14, {text: 'The corrected wording.', provenance: {
        derivedFromId: 11, scores: [{model: 'sim', value: 0.93}],
      }}),
    ],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  const link = list().getByRole('link', {name: 'derived from statement 12'});
  expect(link).toHaveAttribute('href', '#statement-11');
  expect(link).toHaveTextContent('↳ #12');
  expect(document.getElementById('statement-11')).toHaveTextContent('The original wording.');
  expect(link.closest('.admin-row__source')).toHaveTextContent('· sim 0.93');
});

test('the search box filters the loaded text and says when nothing is left', async () => {
  serveWorkspace({
    pending: [],
    approved: [statement(11, {text: 'Bicycle parking near the station.'}),
      statement(12, {text: 'More trees on the square.'})],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  fireEvent.change(screen.getByLabelText('Search statements'), {target: {value: 'trees'}});
  expect(list().getByRole('listitem')).toHaveTextContent('More trees on the square.');
  expect(page().queryByText(/Bicycle parking/)).toBeNull();

  fireEvent.change(screen.getByLabelText('Search statements'), {target: {value: 'nothing here'}});
  expect(page().getByText('No statements match the search.')).toBeVisible();
  expect(page().queryByText('No statements yet.')).toBeNull();
});

test('the empty list says whether there are no statements at all or none in this view', async () => {
  serveWorkspace({pending: [statement(20, {moderation: 'pending'})], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  expect(page().getByText('No approved statements yet.')).toBeVisible();
  expect(page().queryByText('No statements yet.')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Show hidden'}));
  expect(page().getByText('No hidden statements yet.')).toBeVisible();
});

test('a consultation without statements says so once', async () => {
  serveWorkspace({pending: [], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  expect(page().getByText('No statements yet.')).toBeVisible();
});

test('statements that could not be loaded are an error, not an empty consultation', async () => {
  // The workspace answers 200 with empty lists when the voting service is unreachable.
  serveWorkspace({pending: [], approved: [], hidden: []}, false);
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  // Said once, where the list would be, as on the Queue: no toast repeating it (#473 C6).
  const errors = page().getAllByText('Could not load statements. Check server logs.');
  expect(errors).toHaveLength(1);
  expect(errors[0]).toHaveAttribute('role', 'alert');
  expect(errors[0]!.closest('.admin-shell__notices')).toBeNull();
  expect(document.querySelector('.admin-shell__notices')).toBeEmptyDOMElement();
  for (const text of ['No statements yet.', 'No approved statements yet.',
    'No statements match the search.']) {
    expect(page().queryByText(text)).toBeNull();
  }
});

test('the switch, sort and search sit directly above the list, seeding below it', async () => {
  serveWorkspace({pending: [], approved: [statement(11)], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  const toolbar = document.querySelector('.admin-toolbar')!;
  const rows = document.querySelector('.admin-rows')!;
  expect(toolbar.nextElementSibling).toBe(rows);
  const seed = screen.getByRole('button', {name: 'Add seed statement'});
  expect(rows.compareDocumentPosition(seed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test('sorting by lineage puts a correction under its source', async () => {
  serveWorkspace({
    pending: [],
    approved: [
      statement(11, {text: 'The original wording.'}),
      statement(14, {text: 'The corrected wording.', provenance: {
        derivedFromId: 11, scores: [{model: 'sim', value: 1}],
      }}),
    ],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  fireEvent.change(screen.getByRole('combobox', {name: 'Sort'}), {target: {value: 'based-on'}});
  const texts = list().getAllByRole('listitem')
    .map((row) => row.querySelector('.admin-row__text')?.textContent ?? '');
  expect(texts[0]).toContain('The original wording.');
  expect(texts[1]).toContain('The corrected wording.');
});

test('"Based on" follows a line of corrections all the way down, as the queue does', async () => {
  // One shared sort for the Moderation queue and this list: a correction of a correction
  // sits under its own source, not after the next unrelated statement.
  serveWorkspace({
    pending: [],
    approved: [
      statement(11, {text: 'The original wording.'}),
      statement(12, {text: 'An unrelated statement.'}),
      statement(14, {text: 'The corrected wording.', provenance: {
        derivedFromId: 11, scores: [{model: 'sim', value: 1}],
      }}),
      statement(16, {text: 'The corrected correction.', provenance: {
        derivedFromId: 14, scores: [{model: 'sim', value: 1}],
      }}),
    ],
    hidden: [],
  });
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  fireEvent.change(screen.getByRole('combobox', {name: 'Sort'}), {target: {value: 'based-on'}});
  const texts = list().getAllByRole('listitem')
    .map((row) => row.querySelector('.admin-row__text')?.textContent ?? '');
  expect(texts.map((text) => text.split('↳')[0]?.trim().replace(/\s+/g, ' '))).toEqual([
    expect.stringContaining('The original wording.'),
    expect.stringContaining('The corrected wording.'),
    expect.stringContaining('The corrected correction.'),
    expect.stringContaining('An unrelated statement.'),
  ]);
});

test('seeding and importing are still on this page', async () => {
  serveWorkspace({pending: [], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  expect(screen.getByLabelText('Statement text (max 280 characters)')).toBeVisible();
  expect(screen.getByRole('button', {name: 'Add seed statement'})).toBeVisible();
  expect(screen.getByRole('button', {name: 'Import statements'})).toBeVisible();
  expect(screen.getByLabelText('Statements (one per line)')).toHaveAccessibleDescription(
    /up to 280 characters each. Blank lines are ignored/);
  // The Approval control is a setting, and lives on Settings > Basics (#478).
  expect(screen.queryByRole('radio', {name: /^Moderate every statement/})).toBeNull();
});

test('a seed statement over 280 characters is kept in full and waits at Add until it fits', async () => {
  serveWorkspace({pending: [], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  // Catches the browser cutting a pasted seed silently (#558).
  const text = await screen.findByLabelText('Statement text (max 280 characters)', {}, {timeout: 10_000});
  const add = screen.getByRole('button', {name: 'Add seed statement'});
  expect(text).not.toHaveAttribute('maxlength');
  const over = 'x'.repeat(281);
  fireEvent.change(text, {target: {value: over}});
  expect(text).toHaveValue(over);
  expect(add).toBeDisabled();
  expect(text).toHaveAttribute('aria-invalid', 'true');
  expect(document.getElementById('seed-count')).not.toHaveTextContent('281 / 280');
  fireEvent.change(text, {target: {value: over.slice(1)}});
  expect(add).toBeEnabled();
  expect(text).not.toHaveAttribute('aria-invalid');
});

test('a seed statement\'s result and refusal are said under its form, never as a toast', async () => {
  serveWorkspace({pending: [], approved: [], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  const text = await screen.findByLabelText('Statement text (max 280 characters)', {}, {timeout: 10_000});
  fireEvent.change(text, {target: {value: 'A new seed.'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add seed statement'}));
  // Each form has its own always-mounted status region; the seed form's says it.
  const status = within(text.closest('form')!).getByRole('status');
  await waitFor(() => expect(status).toHaveTextContent('Seed statement added.'));
  expect(document.querySelector('.admin-shell__notices')).toBeEmptyDOMElement();

  // A refusal keeps what was typed and says why at the same place.
  server.use(http.post(STATEMENTS_URL, () => HttpResponse.json({
    error: {code: 'derived_statement_not_found', message: 'Not found.'},
  }, {status: 404})));
  fireEvent.change(text, {target: {value: 'A corrected seed.'}});
  fireEvent.change(screen.getByLabelText(/Corrects statement/), {target: {value: '99'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add seed statement'}));
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Statement #99 was not found in this consultation');
  expect(alert.closest('form')).toBe(text.closest('form'));
  expect(text).toHaveValue('A corrected seed.');
  expect(document.querySelector('.admin-shell__notices')).toBeEmptyDOMElement();
});

test('a statement row moderates with the Queue\'s glyphs, and can go back to unmoderated', async () => {
  serveWorkspace({pending: [], approved: [statement(5)], hidden: []});
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  const row = list().getByRole('listitem');
  const approve = within(row).getByRole('button', {name: 'Approve statement 6'});
  const hide = within(row).getByRole('button', {name: 'Hide statement 6'});
  const back = within(row).getByRole('button', {name: 'Move statement 6 back to unmoderated'});
  // The same icon-only buttons as Moderation › Queue, named by their words.
  for (const button of [approve, hide, back]) {
    expect(button).toHaveClass('admin-row__glyph');
    expect(button).toHaveAttribute('title', button.getAttribute('aria-label'));
  }
  expect(approve.querySelector('[aria-hidden="true"]')).toHaveTextContent('✓');
  expect(approve).toBeDisabled();
  expect(hide).toBeEnabled();
  expect(within(row).queryByRole('button', {name: /^(approve|hide|pending)$/})).toBeNull();
});

test('while seeding is closed its forms are not shown, and nothing explains why', async () => {
  serveWorkspace({pending: [], approved: [statement(5)], hidden: []}, true, false);
  renderContent(<AdminStatementsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/statements');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  // A control works now or is not there: no locked form, no "Seed statements locked".
  expect(screen.queryByRole('button', {name: 'Add seed statement'})).toBeNull();
  expect(screen.queryByRole('button', {name: 'Import statements'})).toBeNull();
  expect(screen.queryByText(/locked|Statement submission is closed/)).toBeNull();
  // Nor a help card about how the page works.
  expect(screen.queryByText(/How statement management works/)).toBeNull();
  expect(list().getByRole('listitem')).toHaveTextContent('Statement number 5.');
});

test('Arguments shows the parent statement, filters and moderation controls', async () => {
  renderContent(<AdminArgumentsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/arguments');
  await screen.findByText('A useful supporting argument.');
  expect(page().getByRole('link', {name: 'Arguments'})).toHaveAttribute('aria-current', 'page');
  expect(page().getByText(/An approved seed statement/)).toBeVisible();
  expect(page().getByText(/quiet-otter/)).toBeVisible();
  expect(page().getByRole('button', {name: /^Hide/})).toBeVisible();
  fireEvent.change(page().getByLabelText('Show arguments'), {target: {value: 'hidden'}});
  expect(page().getByText('No arguments match this filter.')).toBeVisible();
});

test('participants are one row each, with today’s figures and the access control', async () => {
  renderContent(<AdminParticipantsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/participants');

  await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000});
  expect(screen.getByRole('navigation', {name: 'Content'})
    .querySelector('[aria-current="page"]')).toHaveTextContent('Participants');
  const row = list().getByRole('listitem');
  expect(row).toHaveTextContent('Example editor');
  // Today's columns, as facts about the person.
  expect(row).toHaveTextContent('8 / 12');
  expect(row).toHaveTextContent('Statements remaining');
  expect(row).toHaveTextContent('Arguments submitted');
  // One date rendering for the console: a <time> in the reader's language.
  expect(row).toHaveTextContent('13 Aug 2026');
  expect(row.querySelector('time')).toHaveAttribute('title', expect.stringMatching(/ UTC$/));
  // The access control is Moderation › People's: a labelled field and a text button in
  // the row's block form, not a boxed red button under a bare input (#473 D2). Both carry
  // the person's name after the visible words, to tell this row's from the next one's.
  expect(within(row).getByRole('textbox', {name: 'Reason (optional) — Example editor'})).toBeVisible();
  const block = within(row).getByRole('button', {name: 'Block — Example editor'});
  expect(block).toHaveClass('admin-row__text-button');
  expect(block.closest('form')).toHaveClass('admin-row__block-form');
  expect(block).not.toHaveClass('btn-danger');

  // Once banned, the row says "Blocked since …" once, beside the name.
  fireEvent.click(within(row).getByRole('button', {name: 'Block — Example editor'}));
  await within(row).findByRole('button', {name: 'Unblock — Example editor'});
  expect(row).toHaveTextContent('Example editor · Blocked since 13 Aug 2026');
  expect(row.textContent?.match(/since/g)).toHaveLength(1);
});

test('the access-code roster links only to consultation totals', async () => {
  server.use(http.get(new URL('/api/v1/admin/conversations/7/settings', location.origin).toString(),
    () => HttpResponse.json({data: {conversation: {gatingType: 'voucher'}}})));
  renderContent(<AdminParticipantsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/participants');
  const link = await screen.findByRole('link', {name: 'View totals by code batch'});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/settings/vouchers');
  expect(link.closest('.admin-row')).toBeNull();
  expect(screen.getByText(/protects each participant’s pseudonym/)).toBeVisible();
});

test('participants have their local roles and join day without a time of day', async () => {
  server.use(http.get(new URL('/api/v1/admin/conversations/7/participants', location.origin).toString(),
    () => HttpResponse.json({data: {participants: [{
      participantId: 1, username: 'Example editor', pseudonym: 'quiet-otter', roles: ['moderator', 'organizer'],
      joinedOn: '2026-07-14', arguments: {submitted: 0, prioritized: 0}, access: {banned: false},
    }], dataAvailability: {statementProgress: true}}})));
  renderContent(<AdminParticipantsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/participants');
  await screen.findByText('Joined 14 Jul 2026', {exact: false});
  expect(list().getByRole('listitem')).toHaveTextContent('Moderator · Organizer · Joined 14 Jul 2026');
});

test('under a key-id catalogue Statements is all keys, apart from its data', async () => {
  renderAsQqx();
  serveWorkspace({pending: [], approved: [statement(5)], hidden: []});
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/admin/conversations/7/content/statements']}>
        <Suspense fallback={null}>
          <MessageProvider><AdminStatementsPage conversationId={7} csrfToken={csrf} /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await screen.findByRole('heading', {name: '(admin-shell-content)', level: 1}, {timeout: 10_000});
  expect(untranslatedCopy([document.querySelector('.admin-page')], [
    'Statement number 5.',
  ])).toEqual([]);
});

test('Arguments can be found and moderated in their own list', async () => {
  renderContent(<AdminArgumentsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/arguments');
  expect(await screen.findByText('A useful supporting argument.')).toBeVisible();
  expect(screen.getByRole('button', {name: /Hide .*A useful supporting argument/})).toBeVisible();
  const search = screen.getByRole('searchbox', {name: 'Search arguments'});
  fireEvent.change(search, {target: {value: 'absent'}});
  expect(screen.queryByText('A useful supporting argument.')).toBeNull();
  fireEvent.change(search, {target: {value: 'USEFUL'}});
  expect(screen.getByText('A useful supporting argument.')).toBeVisible();
});

test('possible duplicates compare wording on the same side only', () => {
  const base = {createdAt: null, proposerPseudonym: null, hidden: false, side: 'pro' as const};
  const text = 'These changes would benefit all local communities';
  const hints = possibleDuplicates([
    {...base, id: 1, body: text},
    {...base, id: 2, body: text.toUpperCase() + '!'},
    {...base, id: 3, body: text.replace('local', 'rural')},
    {...base, id: 4, side: 'con', body: text},
    {...base, id: 5, body: 'A different idea'},
  ]);
  expect([...hints.keys()].sort()).toEqual([1, 2, 3]);
});

test('a moderator can keep one visible argument and restore the other with its own ratings', async () => {
  const base = new URL('/api/v1/admin/conversations/7/', location.origin);
  const sent: unknown[] = [];
  const original = {id: 20, side: 'pro', body: 'Local budgets help.', hidden: false};
  const duplicate = {...original, id: 21, body: 'Local budgets help!'};
  server.use(
    http.get(new URL('featured-statements', base).toString(), () => HttpResponse.json({data: {selected: [{
      statementId: 7, text: 'More autonomy', hidden: false, arguments: [original, duplicate],
    }]}})),
    http.put(new URL('featured-arguments/21', base).toString(), async ({request}) => {
      const body = await request.json() as {hidden: boolean};
      sent.push({body, csrf: request.headers.get('X-CSRFToken')});
      duplicate.hidden = body.hidden;
      return HttpResponse.json({data: {argumentId: 21, hidden: body.hidden, changed: true}});
    }),
  );
  renderContent(<AdminArgumentsPage conversationId={7} csrfToken={csrf} />,
    '/admin/conversations/7/content/arguments');
  const filter = await screen.findByRole('checkbox', {name: 'Show possible duplicates only'});
  expect(screen.queryByRole('button', {name: /as a duplicate/})).toBeNull();
  fireEvent.click(filter);
  expect(screen.getByText(/Ratings stay with each argument/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Hide #21 as a duplicate of #20'}));
  const restore = await screen.findByRole('button', {name: /Unhide — Local budgets help!/});
  expect(screen.queryByRole('button', {name: /as a duplicate/})).toBeNull();
  expect(sent).toEqual([{body: {hidden: true, duplicateOf: 20}, csrf}]);
  fireEvent.click(restore);
  expect(await screen.findByRole('button', {name: 'Hide #21 as a duplicate of #20'})).toBeVisible();
  expect(sent[1]).toEqual({body: {hidden: false}, csrf});
});

test('hiding or deleting an argument moves focus to the next row and is announced', async () => {
  const url = new URL('/api/v1/admin/conversations/7/', globalThis.location.origin).toString();
  const argument = (id: number) => ({id, side: 'pro', body: `Argument body ${id}`, proposerPseudonym: null, hidden: false, createdAt: null});
  let rows = [argument(1), argument(2), argument(3)];
  const {data} = await (await fetch(`${url}featured-statements`)).json() as {data: components['schemas']['AdminFeaturedWorkspace']};
  server.use(
    http.get(`${url}featured-statements`, () => HttpResponse.json({data: {...data, selected: [{...data.selected[0], arguments: rows}]}})),
    http.put(`${url}featured-arguments/:id`, ({params}) => {
      rows = rows.map((row) => row.id === Number(params.id) ? {...row, hidden: true} : row);
      return HttpResponse.json({data: {}});
    }),
    http.delete(`${url}featured-arguments/:id`, ({params}) => {
      rows = rows.filter((row) => row.id !== Number(params.id));
      return HttpResponse.json({data: {}});
    }),
  );
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    renderContent(<AdminArgumentsPage conversationId={7} csrfToken={csrf} />, '/admin/conversations/7/content/arguments');
    await screen.findByText('Argument body 3', {}, {timeout: 10_000});
    const announced = () => document.querySelector('.admin-shell__announcer[aria-live="polite"]')!.textContent;
    const button = (name: string) => page().getByRole('button', {name});

    fireEvent.click(button('Delete — Argument body 3'));
    await waitFor(() => expect(button('Hide — Argument body 2')).toHaveFocus());
    expect(announced()).toContain('3');

    fireEvent.change(page().getByLabelText('Show arguments'), {target: {value: 'visible'}});
    fireEvent.click(button('Hide — Argument body 2'));
    await waitFor(() => expect(button('Hide — Argument body 1')).toHaveFocus());
    expect(announced()).toContain('2');

    fireEvent.click(button('Delete — Argument body 1'));
    await waitFor(() => expect(page().getByRole('status')).toHaveFocus());
  } finally {
    confirmation.mockRestore();
  }
});
