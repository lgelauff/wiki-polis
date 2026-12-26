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
  guidance: {recommendedCount: 15, note: 'Choose across viewpoints.', agreementFloor: 10, agreementMarkShare: 0.7},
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
