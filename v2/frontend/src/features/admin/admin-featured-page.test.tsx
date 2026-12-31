import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminFeaturedPage} from './admin-featured-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {renderAsQqx} from '../../test/i18n';
import {emptyFeaturedAdvice} from '../../test/handlers';
import {server} from '../../test/server';

type Workspace = components['schemas']['AdminFeaturedWorkspace'];
type Candidate = components['schemas']['AdminFeaturedCandidate'];

const FEATURED_URL = new URL(
  '/api/v1/admin/conversations/7/featured-statements', globalThis.location.origin,
).toString();

const candidate = (votes: Candidate['votes']): Candidate => ({
  statementId: 42,
  text: 'A representative statement',
  seed: true,
  provenance: null,
  votes,
});

const workspace = (candidates: Candidate[]): Workspace => ({
  conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
  selected: [],
  candidates,
  dataAvailability: {candidates: true},
  phase: {argumentMappingActive: false, informedVotingLive: false},
  guidance: {recommendedCount: 15, note: 'Choose across viewpoints.', agreementFloor: 10, agreementMarkShare: 0.7, advice: emptyFeaturedAdvice},
  capabilities: {manage: true, correctText: false},
  links: {self: FEATURED_URL, lifecycle: '/admin/conversations/7/lifecycle'},
});

function serve(payload: Workspace) {
  server.use(http.get(FEATURED_URL, () => HttpResponse.json({data: payload})));
}

/** The locale is left to the provider, so that `renderAsQqx()` renders message keys. */
function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider>
            <AdminFeaturedPage conversationId={7} csrfToken="test-csrf-token" />
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function agreementCell() {
  const row = await screen.findByRole('row', {name: /A representative statement/});
  const header = screen.getByRole('columnheader', {name: '(featured-th-agreement)'});
  const column = [...header.parentElement!.children].indexOf(header);
  const cell = within(row).getAllByRole('cell')[column];
  if (!cell) throw new Error('no Agreement cell in the candidate row');
  return cell;
}

test('the server\'s share is shown as a whole percentage, and the note is tied to the table', async () => {
  renderAsQqx();
  serve(workspace([candidate({agree: 13, pass: 2, disagree: 7, total: 22, agreementPercent: 65, agreementMarked: false})]));
  renderPage();

  const cell = await agreementCell();
  expect(cell).toHaveTextContent(/^65\s?%$/);
  expect(within(cell).queryByRole('img')).toBeNull();
  const note = screen.getByText('(featured-agreement-note: 10)');
  expect(screen.getByRole('table')).toHaveAttribute('aria-describedby', note.id);
});

test('a share at or above the mark share carries a mark that names itself', async () => {
  renderAsQqx();
  serve(workspace([candidate({agree: 15, pass: 2, disagree: 5, total: 22, agreementPercent: 75, agreementMarked: true})]));
  renderPage();

  const cell = await agreementCell();
  expect(within(cell).getByRole('img', {name: /^\(featured-agreement-mark: 70\s?%\)$/})).toBeVisible();
});

test('a share the server withheld says so, with the floor it sent', async () => {
  renderAsQqx();
  // Below the floor the server withholds the split too (#233); only the total is sent.
  serve(workspace([candidate({agree: null, pass: null, disagree: null, total: 18, agreementPercent: null, agreementMarked: false})]));
  renderPage();

  const cell = await agreementCell();
  expect(cell).toHaveTextContent('(featured-agreement-few: 10)');
  expect(within(cell).queryByRole('img')).toBeNull();
  // Each withheld count shows a dash to the eye and gives a screen reader the reason.
  const row = within(cell.closest('tr')!);
  const withheld = row.getAllByRole('cell').filter((td) => td.querySelector('[aria-hidden="true"]')?.textContent === '—');
  expect(withheld).toHaveLength(3);
  for (const td of withheld) expect(td.querySelector('.sr-only')).toHaveTextContent('(featured-agreement-few: 10)');
  expect(row.getByRole('cell', {name: '18'})).toBeInTheDocument();
});

/** Correcting a typo in a selected statement (#600). */
const selectedRow = {
  canCorrect: true,
  featuredId: 5, statementId: 11, text: 'We shoud meet less.', hidden: false, systemSuggested: false,
  provenance: null, arguments: [],
};
const TEXT_URL = new URL(
  '/api/v1/admin/conversations/7/featured-selections/5/text', globalThis.location.origin,
).toString();

test('without the capability a selected statement offers no correction', async () => {
  serve({...workspace([]), selected: [selectedRow]});
  renderAsQqx();
  renderPage();

  await screen.findByText('We shoud meet less.', {exact: false}, {timeout: 10_000});
  expect(screen.queryByRole('button', {name: /featured-correct-button/})).toBeNull();
});

test('an organizer corrects the text in a labelled field and the row reloads', async () => {
  serve({...workspace([]), selected: [selectedRow], capabilities: {manage: true, correctText: true}});
  const sent: unknown[] = [];
  server.use(http.put(TEXT_URL, async ({request}) => {
    sent.push(await request.json());
    return HttpResponse.json({data: {featuredId: 5, statementId: 11, text: 'We should meet less.', changed: true, links: {featured: FEATURED_URL}}});
  }));
  renderAsQqx();
  renderPage();

  fireEvent.click(await screen.findByRole('button', {name: /featured-correct-button/}, {timeout: 10_000}));
  const field = screen.getByRole('textbox', {name: '(featured-correct-label: 12)'});
  expect(field).toHaveFocus();
  expect(field).toHaveAccessibleDescription(/featured-correct-hint/);
  fireEvent.change(field, {target: {value: ' We should meet less. '}});
  fireEvent.click(screen.getByRole('button', {name: '(admin-save)'}));

  await waitFor(() => expect(sent).toEqual([{text: 'We should meet less.'}]));
  await waitFor(() => expect(screen.queryByRole('textbox', {name: /featured-correct-label/})).toBeNull());
  await waitFor(() => expect(screen.getByRole('button', {name: /featured-correct-button/})).toHaveFocus());
});

test('cancelling a correction returns focus to its button', async () => {
  serve({...workspace([]), selected: [selectedRow], capabilities: {manage: true, correctText: true}});
  renderAsQqx();
  renderPage();

  fireEvent.click(await screen.findByRole('button', {name: /featured-correct-button/}, {timeout: 10_000}));
  fireEvent.click(screen.getByRole('button', {name: '(common-cancel)'}));

  await waitFor(() => expect(screen.getByRole('button', {name: /featured-correct-button/})).toHaveFocus());
});

test('a correction refused because approval changed says so at the field and keeps the text', async () => {
  serve({...workspace([]), selected: [selectedRow], capabilities: {manage: true, correctText: true}});
  server.use(http.put(TEXT_URL, () => {
    // Approval changed meanwhile: from now on the workspace no longer offers correcting.
    serve({...workspace([]), selected: [selectedRow], capabilities: {manage: true, correctText: false}});
    return HttpResponse.json(
      {error: {code: 'correction_closed', message: 'SERVER ENGLISH', details: {reason: 'not_approved'}}}, {status: 409},
    );
  }));
  renderAsQqx();
  renderPage();

  fireEvent.click(await screen.findByRole('button', {name: /featured-correct-button/}, {timeout: 10_000}));
  const field = screen.getByRole('textbox', {name: '(featured-correct-label: 12)'});
  fireEvent.change(field, {target: {value: 'We should meet less.'}});
  fireEvent.click(screen.getByRole('button', {name: '(admin-save)'}));

  expect(await screen.findByRole('alert')).toHaveTextContent('(featured-correct-closed)');
  expect(field).toHaveValue('We should meet less.');
  expect(field).toHaveAccessibleDescription(/featured-correct-closed/);

  // The page reloaded on the refusal, so closing the field leaves no Correct button.
  fireEvent.click(screen.getByRole('button', {name: '(common-cancel)'}));
  await waitFor(() => expect(screen.queryByRole('button', {name: /featured-correct-button/})).toBeNull());
});

/** An argument row as text, the way it reads without the console stylesheet (a reader view,
 *  a translation, a copy, a screen reader's line): the body once, apart from its author (#758). */
test('an argument row reads its body once, apart from the pseudonym after it', async () => {
  const body = 'A synthetic argument body that is long enough to be cut short in a row name.';
  serve({...workspace([]), selected: [{...selectedRow, arguments: [{
    id: 71, side: 'pro', body, proposerPseudonym: 'calm-heron', hidden: false, createdAt: '2026-08-13T10:00:00Z',
  }]}]});
  renderAsQqx();
  renderPage();

  const row = (await screen.findByText(body, {}, {timeout: 10_000})).closest('li')!;
  const text = row.textContent!;
  expect(text.split(body.slice(0, 30))).toHaveLength(2);
  expect(text).toMatch(/argument body that is long enough to be cut short in a row name\.\s+calm-heron/);
  // Each control still names the argument it acts on.
  for (const button of within(row).getAllByRole('button')) {
    expect(button).toHaveAccessibleName(expect.stringContaining(body.slice(0, 30)));
  }
});

test('switching goals ranks the Explore counts without choosing anything', async () => {
  const data = workspace([
    {...candidate({agree: 5, pass: 2, disagree: 5, total: 12, agreementPercent: 50, agreementMarked: false}),
      statementId: 0, text: 'Divided'},
    {...candidate({agree: 14, pass: 2, disagree: 4, total: 20, agreementPercent: 78, agreementMarked: true}),
      statementId: 1, text: 'Near the line'},
    {...candidate({agree: 10, pass: 0, disagree: 0, total: 10, agreementPercent: 100, agreementMarked: true}),
      statementId: 2, text: 'Unanimous'},
    {...candidate({agree: null, pass: null, disagree: null, total: 9, agreementPercent: null, agreementMarked: false}),
      statementId: 3, text: 'Few responses'},
  ]);
  data.guidance.advice = {...emptyFeaturedAdvice, clearMajority: [1], strongMajority: [2, 1, 0], divided: [0, 1, 2]};
  serve(data);
  const selected: string[] = [];
  server.use(http.put(FEATURED_URL + '/:id', ({params}) => {
    selected.push(String(params.id));
    return HttpResponse.json({data: {featuredId: 51, statementId: Number(params.id), changed: true}});
  }));
  renderPage();
  const goal = await screen.findByRole('combobox', {name: 'Choose a goal'});
  const choose = (value: string) => fireEvent.change(goal, {target: {value}});
  const labels = () => screen.getAllByRole('button', {name: /^Confirm/}).map((el) => el.getAttribute('aria-label'));
  expect(labels()).toEqual(['Confirm — #1', 'Confirm — #2', 'Confirm — #3', 'Confirm — #4']);
  choose('clearMajority');
  expect(goal).toHaveAccessibleDescription(/at least 70% agreed.*60% to 80%.*at least 10 responses/);
  expect(labels()).toEqual(['Confirm — #2']);
  expect(screen.queryByRole('columnheader', {name: 'Agreement'})).toBeNull();
  expect(screen.getAllByRole('columnheader').map((th) => th.textContent)).toEqual([
    'Rank', 'Number', 'Text', 'Seed', 'Agree', 'No opinion', 'Disagree', 'Responses', 'Actions',
  ]);
  expect(screen.getAllByRole('cell').map((td) => td.textContent)).toEqual([
    '1', '2', 'Near the line', '✓', '14', '2', '4', '20', 'Confirm',
  ]);
  choose('strongMajority');
  expect(goal).toHaveAccessibleDescription(/highest share of agree/);
  expect(labels()).toEqual(['Confirm — #3', 'Confirm — #2', 'Confirm — #1']);
  choose('divided');
  expect(goal).toHaveAccessibleDescription(/agree and disagree responses are closest/);
  expect(labels()).toEqual(['Confirm — #1', 'Confirm — #2', 'Confirm — #3']);
  expect(selected).toEqual([]);

  fireEvent.click(screen.getByRole('button', {name: 'Confirm — #2'}));
  await waitFor(() => expect(selected).toEqual(['1']));
  expect(goal).toHaveValue('divided');
  choose('all');
  expect(screen.getByText('Few responses')).toBeVisible();
});

test('an empty advice view explains the server thresholds and still allows manual selection', async () => {
  renderAsQqx();
  const data = workspace([candidate({agree: null, pass: null, disagree: null, total: 10, agreementPercent: null, agreementMarked: false})]);
  data.guidance.advice = {...emptyFeaturedAdvice, clearMajorityPercent: 75};
  data.guidance.agreementFloor = 15;
  serve(data);
  renderPage();
  const goal = await screen.findByRole('combobox', {name: '(featured-advice-label)'});
  fireEvent.change(goal, {target: {value: 'clearMajority'}});
  expect(goal).toHaveAccessibleDescription(/featured-advice-clear-rule: 75%, 65%, 85%/);
  expect(goal).toHaveAccessibleDescription(/featured-advice-minimum: 10, 15/);
  expect(screen.getByText('(featured-advice-empty)')).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.getByRole('spinbutton', {name: '(featured-label-number)'})).toBeVisible();
});

test('the typed number features the statement shown with that number', async () => {
  serve(workspace([]));
  const sent: string[] = [];
  server.use(http.put(`${FEATURED_URL}/:statementId`, ({params}) => {
    sent.push(String(params.statementId));
    return HttpResponse.json({error: {code: 'not_found', message: 'x'}}, {status: 404});
  }));
  renderAsQqx();
  renderPage();

  // #12 on every console page is Polis statement 11.
  const field = await screen.findByRole('spinbutton', {name: '(featured-label-number)'}, {timeout: 10_000});
  expect(field).toHaveAttribute('min', '1');
  fireEvent.change(field, {target: {value: '12'}});
  fireEvent.click(screen.getByRole('button', {name: '(featured-addnumber-heading)'}));
  await waitFor(() => expect(sent).toEqual(['11']));

  // There is no statement #0: nothing is sent.
  await screen.findByRole('alert');
  fireEvent.change(field, {target: {value: '0'}});
  fireEvent.submit(field.closest('form')!);
  expect(sent).toEqual(['11']);
});
