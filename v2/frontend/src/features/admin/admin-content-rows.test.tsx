import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminParticipantsPage} from './admin-participants-page';
import {AdminStatementsPage} from './admin-statements-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {createMessage} from '../../i18n/messages';
import {server} from '../../test/server';

/** Content rows (pr-check #524 items): the statement number on every row, a moderation
 *  action that keeps keyboard focus on the list and says what it did, an import that does
 *  not call a failure "skipped" nor throw the failed lines away, and Participants by
 *  pseudonym for a viewer the roster sends no username. */

type Statement = components['schemas']['AdminStatement'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const STATEMENTS_URL = url('/api/v1/admin/conversations/7/statements');
const PEOPLE_URL = url('/api/v1/admin/conversations/7/participants');
const m = (key: string, ...params: (string | number)[]) => params.reduce<string>(
  (text, value, index) => text.replace(`$${index + 1}`, String(value)), testMessages[key]!,
);

function statement(id: number, moderation: Statement['moderation']): Statement {
  return {
    id, text: `Statement text ${id}.`, moderation, seed: false, meta: false, hasResponses: false, featured: false,
    votes: {agree: 1, pass: 0, disagree: 0}, provenance: null,
  };
}

function serveWorkspace(lists: {pending?: Statement[]; approved?: Statement[]; hidden?: Statement[]}, correctText = false) {
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    statements: {pending: lists.pending ?? [], approved: lists.approved ?? [], hidden: lists.hidden ?? []},
    moderationPolicy: {mode: 'moderate', newStatements: 'pending', available: true},
    dataAvailability: {statements: true},
    seeding: {allowed: true, lockReason: null, maxStatementsPerImport: 20, maxCharactersPerStatement: 280},
    capabilities: {moderate: true, seed: true, correctText},
    links: {self: STATEMENTS_URL, lifecycle: '/admin/conversations/7'},
  }})));
  server.use(http.put(url('/api/v1/admin/conversations/7/statements/:statementId/moderation'),
    async ({params, request}) => {
      const body = await request.json() as {status: string};
      return HttpResponse.json({data: {
        statementId: Number(params.statementId), status: body.status, links: {statements: STATEMENTS_URL},
      }});
    }));
}

function renderPage(element: React.ReactNode, path: string, client = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">{element}</MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const polite = () => document.querySelector('[aria-live="polite"]');
const rowOf = (id: number) => document.querySelector<HTMLElement>(`[data-row-id="${id}"]`)!;

test('a Statements row shows its number as a muted suffix', async () => {
  serveWorkspace({approved: [statement(12, 'approved')]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  // Polis id 12 is shown as #13: people count statements from 1 (Q58b).
  const number = within(rowOf(12)).getByText('#13', {exact: false});
  expect(number).toHaveClass('admin-row__suffix');
  expect(number.textContent?.trim()).toBe('#13');
  expect(screen.queryByText(m('featured-correct-button'))).toBeNull();
});

test('a moderation action keeps focus on the list and says what it did', async () => {
  serveWorkspace({pending: [statement(11, 'pending'), statement(12, 'pending')]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  fireEvent.click(await screen.findByRole('button',
    {name: new RegExp(m('admin-moderation-state-unmoderated'))}, {timeout: 10_000}));
  const approve = within(rowOf(11)).getByRole('button', {name: /approve/i});
  approve.focus();
  fireEvent.click(approve);

  // The row has left the Unmoderated list: focus is on the next row's first action, not on
  // the document, and the result is read out.
  await waitFor(() => expect(rowOf(11)).toBeNull());
  await waitFor(() => expect(rowOf(12).contains(document.activeElement)).toBe(true));
  expect(document.activeElement?.tagName).toBe('BUTTON');
  expect(polite()).toHaveTextContent(m('admin-moderation-statement-approved', 12));

  // The last row going leaves focus on the empty-list line, and says so too.
  fireEvent.click(within(rowOf(12)).getByRole('button', {name: /hide/i}));
  await waitFor(() => expect(document.activeElement).toHaveClass('admin-empty'));
  expect(polite()).toHaveTextContent(m('admin-moderation-statement-hidden', 13));
});

test('an import the voting service partly refused keeps the text and does not call it skipped', async () => {
  serveWorkspace({});
  server.use(http.post(url('/api/v1/admin/conversations/7/statement-imports'), () => HttpResponse.json({data: {
    outcome: {imported: 1, skippedExisting: 0, skippedDuplicateInput: 0, failedUpstream: 2},
    links: {statements: STATEMENTS_URL},
  }})));
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  const box = (await screen.findAllByRole('textbox', {}, {timeout: 10_000}))
    .find((field) => field.getAttribute('name') === 'statement_texts')!;
  const text = 'First line\nSecond line\nThird line';
  fireEvent.change(box, {target: {value: text}});
  fireEvent.submit(box.closest('form')!);

  await waitFor(() => expect(screen.getAllByText(/not added|could not be added/i).length).toBeGreaterThan(0));
  expect(box).toHaveValue(text);
  const main = screen.getByRole('main');
  expect(main.textContent).not.toMatch(/2 skipped/);
});

test('Participants names a person by pseudonym when the roster sends no username', async () => {
  server.use(http.get(PEOPLE_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    participants: [{
      participantId: 31, username: null, pseudonym: 'blue-heron', statementProgress: null,
      arguments: {submitted: 0, prioritized: 0}, lastEngagementAt: null, canWithdrawAccess: false,
      access: {banned: false, changedAt: null, summary: null},
    }],
    dataAvailability: {statementProgress: true},
    capabilities: {setParticipantAccess: true},
    links: {self: PEOPLE_URL, conversation: '/admin/conversations/7'},
  }})));
  renderPage(<AdminParticipantsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/participants');

  const button = await screen.findByRole('button', {name: /— blue-heron$/}, {timeout: 10_000});
  expect(button.closest('li')).toHaveTextContent(/^blue-heron/);
});

test('withdrawing access asks by pseudonym, sends the participant only, and is not offered twice', async () => {
  const person = (participantId: number, pseudonym: string, canWithdrawAccess: boolean) => ({
    participantId, username: null, pseudonym, statementProgress: null,
    arguments: {submitted: 0, prioritized: 0}, lastEngagementAt: null, canWithdrawAccess,
    access: {banned: false, changedAt: null, summary: null},
  });
  server.use(http.get(PEOPLE_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    participants: [person(31, 'blue-heron', true), person(32, 'wiki-person', false)],
    dataAvailability: {statementProgress: true},
    capabilities: {setParticipantAccess: true},
    links: {self: PEOPLE_URL, conversation: '/admin/conversations/7'},
  }})));
  const sent: Array<{url: string; body: string; csrf: string | null}> = [];
  server.use(http.post(`${PEOPLE_URL}/:participantId/access-withdrawal`, async ({request}) => {
    sent.push({url: request.url, body: await request.text(), csrf: request.headers.get('X-CSRFToken')});
    return HttpResponse.json({data: {participantId: 31, withdrawn: true}});
  }));
  const asked: string[] = [];
  let answer = false;
  vi.stubGlobal('confirm', (question: string) => { asked.push(question); return answer; });
  renderPage(<AdminParticipantsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/participants');
  const label = m('participants-btn-withdraw-access');

  const button = await screen.findByRole('button', {name: `${label} — blue-heron`}, {timeout: 10_000});
  // Offered only on the row the roster marks; red, because it cannot be undone.
  expect(screen.getAllByRole('button', {name: new RegExp(`^${label}`)})).toEqual([button]);
  expect(button).toHaveClass('admin-row__text-button--danger');

  fireEvent.click(button);
  expect(asked).toEqual([m('participants-withdraw-access-confirm', 'blue-heron')]);
  expect(sent).toEqual([]);
  answer = true;
  fireEvent.click(button);

  const row = button.closest('li')!;
  await waitFor(() => expect(within(row).queryByRole('button', {name: new RegExp(`^${label}`)})).toBeNull());
  expect(sent).toEqual([{url: `${PEOPLE_URL}/31/access-withdrawal`, body: '', csrf: 't'}]);
  // Plain text takes the button's place, and takes the focus the button had.
  const done = within(row).getByText(m('participants-access-withdrawn'));
  expect(done.tagName).toBe('SPAN');
  await waitFor(() => expect(done).toHaveFocus());
  await waitFor(() => expect(polite()).toHaveTextContent(m('participants-access-withdrawn')));
  vi.unstubAllGlobals();
});

test('a link to one statement opens Statements on the list that holds it', async () => {
  serveWorkspace({pending: [statement(14, 'pending')], approved: [statement(12, 'approved')]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/content/statements#statement-14');

  // Statement 14 waits for moderation, so the page opens on Unmoderated, not on Approved.
  expect(await screen.findByText('Statement text 14.', {}, {timeout: 10_000})).toBeVisible();
  expect(screen.getByRole('button', {name: new RegExp(m('admin-moderation-state-unmoderated'))}))
    .toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByText('Statement text 12.')).toBeNull();
});

test('moving a statement back to unmoderated is said too', async () => {
  serveWorkspace({approved: [statement(21, 'approved')]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 21.', {}, {timeout: 10_000});
  fireEvent.click(within(rowOf(21)).getByRole('button', {name: /unmoderated|pending/i}));
  await waitFor(() => expect(polite()).toHaveTextContent(m('admin-moderation-statement-unmoderated', 22)));
});

/** Meta statements (#415): seeds only, a warning before changing one people answered. */
function seedRow(id: number, extra: Partial<Statement> = {}): Statement {
  return {...statement(id, 'approved'), seed: true, ...extra};
}

function serveMeta(onPut: (body: {meta: boolean; acknowledgeResponses?: boolean}) => Response) {
  server.use(http.put(url('/api/v1/admin/conversations/7/statements/:statementId/meta'),
    async ({request}) => onPut(await request.json() as {meta: boolean; acknowledgeResponses?: boolean})));
}

/** The meta toggle (#620): one square [m] whose name stays the same and whose aria-pressed
 *  says the state; the hover text says what a press does. */
const toggleOf = (id: number) => within(rowOf(id)).getByRole('button', {name: m('meta-statement-label')});

test('only a seed statement offers the meta toggle, and the toggle alone says a row is meta (#620)', async () => {
  serveWorkspace({approved: [seedRow(12), statement(13, 'approved'), seedRow(14, {meta: true})]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  const off = toggleOf(12);
  expect(off).toBeVisible();
  expect(off).toHaveAttribute('aria-pressed', 'false');
  expect(off).toHaveAttribute('title', m('stmts-meta-mark'));
  expect(off).toHaveTextContent(/^m$/);
  expect(within(rowOf(13)).queryByRole('button', {name: m('meta-statement-label')})).toBeNull();
  const on = toggleOf(14);
  expect(on).toBeVisible();
  expect(on).toHaveAttribute('aria-pressed', 'true');
  expect(on).toHaveAttribute('title', m('stmts-meta-unmark'));
  expect(on).toHaveTextContent(/^m$/);
  // The "· Meta statement" suffix is gone from a row with the toggle: the pressed m says it.
  expect(within(rowOf(14)).queryByText(m('meta-statement-label'), {exact: false})).toBeNull();
  expect(within(rowOf(12)).queryByText(m('meta-statement-label'), {exact: false})).toBeNull();
});

test('a meta statement without the toggle still says it is meta', async () => {
  serveWorkspace({approved: [{...statement(15, 'approved'), meta: true}]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 15.', {}, {timeout: 10_000});
  expect(within(rowOf(15)).queryByRole('button', {name: m('meta-statement-label')})).toBeNull();
  expect(within(rowOf(15)).getByText(m('meta-statement-label'), {exact: false})).toBeVisible();
});

test('a featured seed cannot be marked meta', async () => {
  serveWorkspace({approved: [seedRow(12, {featured: true})]});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  expect(within(rowOf(12)).queryByRole('button', {name: m('meta-statement-label')})).toBeNull();
});

test('marking a seed nobody answered yet goes through at once and is said', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({approved: [seedRow(12)]});
  serveMeta((body) => {
    bodies.push(body);
    return HttpResponse.json({data: {statementId: 12, meta: true, changed: true, links: {statements: STATEMENTS_URL}}});
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  fireEvent.click(toggleOf(12));
  await waitFor(() => expect(polite()).toHaveTextContent(m('flash-meta-marked', 13)));
  expect(bodies).toEqual([{meta: true, acknowledgeResponses: false}]);
  expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'true');
  expect(toggleOf(12)).toHaveAttribute('title', m('stmts-meta-unmark'));
});

test('a seed with responses warns first, and changes only when confirmed', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({approved: [seedRow(12, {hasResponses: true})]});
  serveMeta((body) => {
    bodies.push(body);
    return HttpResponse.json({data: {statementId: 12, meta: true, changed: true, links: {statements: STATEMENTS_URL}}});
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'false');
  // A toggle, not a disclosure: opening the warning does not make it "expanded".
  expect(toggleOf(12)).not.toHaveAttribute('aria-expanded');
  fireEvent.click(toggleOf(12));
  const warning = within(rowOf(12)).getByRole('alert');
  expect(warning).toHaveTextContent(m('stmts-meta-warn-responses', 13));
  expect(bodies).toEqual([]);
  // Asking is not changing: the toggle stays unpressed until the change is confirmed.
  expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'false');

  fireEvent.click(within(warning).getByRole('button', {name: m('common-cancel')}));
  expect(within(rowOf(12)).queryByRole('alert')).toBeNull();
  expect(bodies).toEqual([]);

  fireEvent.click(toggleOf(12));
  fireEvent.click(within(within(rowOf(12)).getByRole('alert')).getByRole('button', {name: m('stmts-meta-mark')}));
  await waitFor(() => expect(bodies).toEqual([{meta: true, acknowledgeResponses: true}]));
  await waitFor(() => expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'true'));
  expect(within(rowOf(12)).queryByRole('alert')).toBeNull();
});

test('unmarking a meta seed with responses warns first too', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({approved: [seedRow(12, {meta: true, hasResponses: true})]});
  serveMeta((body) => {
    bodies.push(body);
    return HttpResponse.json({data: {statementId: 12, meta: false, changed: true, links: {statements: STATEMENTS_URL}}});
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(toggleOf(12));
  const warning = within(rowOf(12)).getByRole('alert');
  expect(bodies).toEqual([]);
  expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'true');

  fireEvent.click(within(warning).getByRole('button', {name: m('stmts-meta-unmark')}));
  await waitFor(() => expect(bodies).toEqual([{meta: false, acknowledgeResponses: true}]));
  await waitFor(() => expect(toggleOf(12)).toHaveAttribute('aria-pressed', 'false'));
});

test('the seed form can add a meta statement, and says when the mark failed', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({});
  server.use(http.post(STATEMENTS_URL, async ({request}) => {
    bodies.push(await request.json());
    return HttpResponse.json({data: {
      statementId: 42, derivedFromId: null, provenanceRecorded: null, metaRecorded: false,
      links: {statements: STATEMENTS_URL},
    }}, {status: 201});
  }));
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');

  const text = await screen.findByLabelText(m('stmts-seed-label'), {}, {timeout: 10_000});
  fireEvent.change(text, {target: {value: 'I would stand as a candidate'}});
  fireEvent.click(screen.getByRole('checkbox', {name: m('stmts-seed-meta-label')}));
  fireEvent.submit(text.closest('form')!);

  await waitFor(() => expect(bodies).toEqual([
    {text: 'I would stand as a candidate', derivedFromId: null, isMeta: true, review: true},
  ]));
  expect(await screen.findByText(m('flash-seed-added-meta-failed', 43))).toBeVisible();
});

/** A quiet note from the fourth meta statement (#322, decision 2026-11-07): counted over the
 *  statements that are not hidden, plain text rather than an alert, and nothing is blocked. */
// The message has {{PLURAL}}, so it is rendered the way the page renders it.
const metaNote = (count: number) => screen.queryByText(createMessage('en', testMessages)('stmts-meta-many', count));

test('three meta statements get no note; a fourth, approved or waiting, does', async () => {
  serveWorkspace({
    approved: [seedRow(1, {meta: true}), seedRow(2, {meta: true}), seedRow(3)],
    pending: [{...statement(4, 'pending'), meta: true}],
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  await screen.findByText('Statement text 1.', {}, {timeout: 10_000});
  expect(metaNote(3)).toBeNull();
  expect(metaNote(4)).toBeNull();
});

test('the fourth meta statement brings the note, as text and not as an alert', async () => {
  serveWorkspace({
    approved: [seedRow(1, {meta: true}), seedRow(2, {meta: true}), seedRow(3, {meta: true})],
    pending: [{...statement(4, 'pending'), meta: true}],
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  await screen.findByText('Statement text 1.', {}, {timeout: 10_000});
  const note = metaNote(4)!;
  expect(note).toBeVisible();
  expect(note).not.toHaveAttribute('role');
  expect(note.closest('[role="alert"], [aria-live]')).toBeNull();
  // Advice only: the seed form and the toggles still work.
  expect(toggleOf(1)).toBeEnabled();
});

test('hidden meta statements are not counted', async () => {
  serveWorkspace({
    approved: [seedRow(1, {meta: true}), seedRow(2, {meta: true}), seedRow(3, {meta: true})],
    hidden: [{...seedRow(5, {meta: true}), moderation: 'hidden'}],
  });
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  await screen.findByText('Statement text 1.', {}, {timeout: 10_000});
  expect(metaNote(3)).toBeNull();
  expect(metaNote(4)).toBeNull();
});

test('marking the fourth meta statement shows the note without a reload', async () => {
  serveWorkspace({approved: [
    seedRow(1, {meta: true}), seedRow(2, {meta: true}), seedRow(3, {meta: true}), seedRow(12),
  ]});
  serveMeta(() => HttpResponse.json({data: {
    statementId: 12, meta: true, changed: true, links: {statements: STATEMENTS_URL},
  }}));
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  await screen.findByText('Statement text 12.', {}, {timeout: 10_000});
  expect(metaNote(3)).toBeNull();
  expect(metaNote(4)).toBeNull();
  fireEvent.click(toggleOf(12));
  await waitFor(() => expect(metaNote(4)).toBeVisible());
});


test('an organizer can correct an approved nonfeatured statement in place', async () => {
  const row = statement(12, 'approved');
  serveWorkspace({approved: [row], pending: [statement(14, 'pending')]}, true);
  const sent: unknown[] = [];
  server.use(http.put(url('/api/v1/admin/conversations/7/statements/12/text'), async ({request}) => {
    sent.push({body: await request.json(), token: request.headers.get('X-CSRFToken')});
    row.text = 'Corrected text.';
    return HttpResponse.json({data: {statementId: 12, featuredId: null, text: row.text, changed: true}});
  }));
  const client = createQueryClient();
  const map = ['conversation-output', 'community-strategy', 'argument-map'];
  const version = ['results-report-version', 'community-strategy', 9, false];
  const other = ['conversation-output', 'other', 'argument-map'];
  for (const key of [map, version, other]) client.setQueryData(key, 'saved');
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements', client);

  const name = `${m('featured-correct-button')} — #13`;
  fireEvent.click(await screen.findByRole('button', {name}, {timeout: 10_000}));
  const field = screen.getByRole('textbox', {name: m('featured-correct-label', 13)});
  expect(field).toHaveFocus();
  expect(field).toHaveValue('Statement text 12.');
  fireEvent.change(field, {target: {value: ' Corrected text. '}});
  fireEvent.click(within(rowOf(12)).getByRole('button', {name: m('admin-save')}));
  await waitFor(() => expect(field).not.toBeInTheDocument());
  expect(await screen.findByText('Corrected text.')).toBeVisible();
  expect(client.getQueryData(map)).toBeUndefined();
  expect(client.getQueryData(other)).toBe('saved');
  expect(client.getQueryData(version)).toBe('saved');
  expect(sent).toEqual([{body: {text: 'Corrected text.'}, token: 't'}]);
  await waitFor(() => expect(screen.getByRole('button', {name})).toHaveFocus());

  fireEvent.click(screen.getByRole('button', {name: new RegExp(m('admin-moderation-state-unmoderated'))}));
  expect(await screen.findByText('Statement text 14.')).toBeVisible();
  expect(screen.queryByText(m('featured-correct-button'))).toBeNull();
});

test('seed advice can be edited away or accepted without changing the author’s text', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({});
  server.use(http.post(STATEMENTS_URL, async ({request}) => {
    const body = await request.json() as {text: string; review: boolean};
    bodies.push(body);
    if (body.review) return HttpResponse.json({data: {advice: [{row: 1, checks: ['scope']}]}});
    return HttpResponse.json({data: {
      statementId: null, derivedFromId: null, provenanceRecorded: null, metaRecorded: null,
      links: {statements: STATEMENTS_URL},
    }}, {status: 201});
  }));
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  const box = await screen.findByLabelText(m('stmts-seed-label'));
  const add = () => fireEvent.click(screen.getByRole('button', {name: m('stmts-seed-submit')}));
  fireEvent.change(box, {target: {value: 'Every proposal needs discussion.'}});
  add();
  expect(await screen.findByText(m('stmts-advice-scope'))).toBeVisible();
  await waitFor(() => expect(screen.getByText(m('stmts-advice-intro'))).toHaveFocus());
  expect(box).toHaveValue('Every proposal needs discussion.');
  expect(bodies).toHaveLength(1);
  const updated = 'Every major proposal needs discussion.';
  fireEvent.change(box, {target: {value: updated}});
  expect(screen.queryByText(m('stmts-advice-scope'))).toBeNull();
  add();
  fireEvent.click(await screen.findByRole('button', {name: m('stmts-advice-add')}));
  await waitFor(() => expect(box).toHaveValue(''));
  expect(bodies.slice(1)).toEqual([true, false].map(review => ({
    text: updated, derivedFromId: null, isMeta: false, review,
  })));
});

test('bulk advice points to the pasted line and preserves all lines when confirmed', async () => {
  const bodies: unknown[] = [];
  serveWorkspace({});
  server.use(http.post(url('/api/v1/admin/conversations/7/statement-imports'), async ({request}) => {
    const body = await request.json() as {statements: string[]; review: boolean};
    bodies.push(body);
    if (body.review) return HttpResponse.json({data: {advice: [{row: 2, checks: ['form']}]}});
    return HttpResponse.json({data: {
      outcome: {imported: 2, skippedExisting: 0, skippedDuplicateInput: 0, failedUpstream: 0},
      links: {statements: STATEMENTS_URL},
    }});
  }));
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  const box = await screen.findByLabelText(m('stmts-import-label'));
  const statements = ['First statement.', 'Should we have a second?'];
  fireEvent.change(box, {target: {value: statements.join('\n\n')}});
  fireEvent.click(screen.getByRole('button', {name: m('stmts-import-submit')}));
  const line = await screen.findByText(m('stmts-advice-line', 3));
  expect(line.closest('li')).toHaveTextContent(m('stmts-advice-form'));
  expect(box).toHaveValue(statements.join('\n\n'));
  fireEvent.click(screen.getByRole('button', {name: m('stmts-advice-import')}));
  await waitFor(() => expect(box).toHaveValue(''));
  expect(bodies).toEqual([{statements, review: true}, {statements, review: false}]);
});

test('pasted CSV lines lose only the apostrophe the export added; typed text stays', async () => {
  serveWorkspace({});
  renderPage(<AdminStatementsPage conversationId={7} csrfToken="t" />, '/admin/conversations/7/content/statements');
  const box = await screen.findByLabelText<HTMLTextAreaElement>(m('stmts-import-label'));
  const paste = (text: string) => fireEvent.paste(box, {clipboardData: {getData: () => text}});

  fireEvent.change(box, {target: {value: "'+1' is a typed line\n"}});
  box.setSelectionRange(box.value.length, box.value.length);
  paste("'-10% budget for travel\n'Free' knowledge");
  expect(box).toHaveValue("'+1' is a typed line\n-10% budget for travel\n'Free' knowledge");
  // The browser itself handles a paste with nothing to restore, or inside a line.
  expect(paste('Plain')).toBe(true);
  expect(paste("'-5")).toBe(true);
});
