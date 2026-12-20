/** #503: after a response, one row Reword | Next statement | Propose, with Next statement
 *  focused. The walkthrough is not here: help becomes cards under #750.
 *
 *  Rendered under qqx, so every assertion is on message keys and structure, never on
 *  wording. */
import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {ConversationWorkspacePage} from './conversation-workspace-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';

type Workspace = components['schemas']['ConversationWorkspace'];
type Explore = components['schemas']['ExploreState'];

const url = (path: string) => new URL(`/api/v1/conversations/community-strategy${path}`, globalThis.location.origin).toString();
const STATEMENTS = ['Synthetic statement one.', 'Synthetic statement two.', 'Synthetic statement three.', 'Synthetic statement four.', 'Synthetic statement five.'];

const workspace = {
  slug: 'community-strategy', title: 'Community strategy', space: 'real', status: 'open',
  descriptionHtml: null, outroHtml: null, viewer: {state: 'participant', pseudonym: 'quiet-otter'},
  spaceWarning: null, scheduledTransition: null, cleanup: false,
  tabs: [{key: 'vote', label: 'Vote', dataHref: url('/explore')}], defaultTab: 'vote', reveal: null,
  statementContribution: {unlockAfter: 2, quota: 3, used: 0},
  capabilities: {participate: true, moderate: false},
  links: {self: url('/workspace'), conversation: '/c/community-strategy', about: '/c/community-strategy/about', join: '/accept/community-strategy', explore: url('/explore')},
} as Workspace;

/** A deck of five synthetic cards; Propose unlocks at the second response. */
function serveDeck() {
  let card = 0;
  const state = (): Explore => ({
    slug: 'community-strategy', title: 'Community strategy', pseudonym: 'quiet-otter',
    currentStatement: {id: 100 + card, text: STATEMENTS[card]!, isMeta: false, isSeed: true},
    progress: {completed: card, total: STATEMENTS.length, remaining: STATEMENTS.length - card, allDone: false},
    newStatement: {unlocked: card >= 2, closed: false, unlockAfter: 2, quota: 3, used: 0, remaining: 3},
    statementChecks: [],
    capabilities: {vote: true, suggestWording: true, submitNewStatement: true},
    links: {self: url('/explore'), about: '/c/community-strategy/about', conversation: '/c/community-strategy'},
  } as Explore);
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace})),
    http.get(url('/explore'), () => HttpResponse.json({data: state()})),
    http.put(url('/statements/:statementId/vote'), async ({params, request}) => {
      const body = await request.json() as {choice: string};
      card += 1;
      return HttpResponse.json({data: {statementId: Number(params.statementId), choice: body.choice, passReason: null, links: {explore: url('/explore')}}});
    }),
  );
}

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/c/community-strategy']}>
        <Suspense fallback={null}>
          <MessageProvider locale="qqx">
            <Routes><Route path="/c/:slug" element={<ConversationWorkspacePage />} /></Routes>
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const nextButton = () => screen.getByRole('button', {name: '(conv-triad-next-title)'});

/** The #505 guard ignores a click on a card that just replaced another; a frozen clock that
 *  a response moves past the guard keeps that a fact about the test, not the machine. */
let clock = 0;
beforeEach(() => {
  clock = 1_000_000;
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
});
afterEach(() => vi.restoreAllMocks());

async function respond(index: number) {
  await screen.findByText(STATEMENTS[index]!, {selector: '#statement-text'}, {timeout: 10_000});
  clock += 5_000;
  fireEvent.click(screen.getByRole('button', {name: '(conv-vote-agree)'}));
  await screen.findByRole('button', {name: '(conv-triad-next-title)'});
}

async function moveOn(index: number) {
  fireEvent.click(nextButton());
  await screen.findByText(STATEMENTS[index + 1]!, {selector: '#statement-text'}, {timeout: 10_000});
}

test('after a response the row is Reword, Next statement, Propose, and Next statement has the focus', async () => {
  serveDeck();
  renderPage();
  await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: 10_000});

  // Catches the row showing before a response, a changed order, the focus going elsewhere,
  // and a locked Propose drawn as a button that does nothing.
  expect(document.getElementById('v2-triad')).toBeNull();
  await respond(0);
  const row = screen.getByRole('group', {name: '(conv-triad-active-label)'});
  expect([...row.children].map((child) => child.id)).toEqual(['triad-suggest', 'triad-next', 'triad-newstmt-locked']);
  expect(within(row).getAllByRole('button')).toHaveLength(2);
  await waitFor(() => expect(nextButton()).toHaveFocus());
  expect(screen.getByRole('button', {name: '(conv-triad-suggest-title)'})).toBe(row.children[0]);
  expect(screen.getByText('(conv-newstmt-unlocks-more: 1)').closest('#triad-newstmt-locked')).not.toBeNull();
});

test('the response takes the vote buttons\' place, and the row is never in it', async () => {
  serveDeck();
  renderPage();
  await respond(0);

  // Catches the vote buttons being dropped after a response, which moves the row up into
  // their place, where a double click lands on it (#505), and hidden vote buttons that can
  // still be reached.
  const band = document.querySelector('.vote-band')!;
  expect(within(band as HTMLElement).getByText('(conv-vote-you-voted: (conv-vote-agree))')).toBeVisible();
  const hidden = band.querySelector('.vote-band-buttons')!;
  expect(hidden).toHaveAttribute('aria-hidden', 'true');
  expect(hidden).toHaveAttribute('inert');
  expect(band.contains(document.getElementById('v2-triad'))).toBe(false);
  expect(screen.queryByRole('button', {name: '(conv-vote-agree)'})).toBeNull();
});

test('the next card has no row until it gets its own response', async () => {
  serveDeck();
  renderPage();
  await respond(0);
  await moveOn(0);

  // Catches the row of the last card staying on the next one, before its response.
  expect(document.getElementById('v2-triad')).toBeNull();
  expect(screen.getByRole('button', {name: '(conv-vote-agree)'})).toBeVisible();
});

test('with every statement answered, only Propose is left in the row', async () => {
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace})),
    http.get(url('/explore'), () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy', pseudonym: 'quiet-otter',
      currentStatement: null,
      progress: {completed: 5, total: 5, remaining: 0, allDone: true},
      newStatement: {unlocked: true, closed: false, unlockAfter: 2, quota: 3, used: 0, remaining: 3},
      statementChecks: [],
      capabilities: {vote: true, suggestWording: true, submitNewStatement: true},
      links: {self: url('/explore'), about: '/c/community-strategy/about', conversation: '/c/community-strategy'},
    } as Explore})),
  );
  renderPage();

  // Catches Reword or Next statement left in the row when there is nothing left to answer.
  const row = await screen.findByRole('group', {name: '(conv-triad-alldone-label)'}, {timeout: 10_000});
  expect([...row.children].map((child) => child.id)).toEqual(['triad-newstmt']);
});

test.each([
  ['Propose', 3, 'triad-newstmt'],
  ['its locked text', 0, 'triad-newstmt-locked'],
])('after the last statement, the focus goes to %s, not to the page', async (_, remaining, id) => {
  let answered = false;
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace})),
    http.get(url('/explore'), () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy', pseudonym: 'quiet-otter',
      currentStatement: answered ? null : {id: 100, text: STATEMENTS[0]!, isMeta: false, isSeed: true},
      progress: {completed: answered ? 1 : 0, total: 1, remaining: answered ? 0 : 1, allDone: answered},
      newStatement: {unlocked: true, closed: false, unlockAfter: 0, quota: 3, used: 3 - remaining, remaining},
      statementChecks: [],
      capabilities: {vote: true, suggestWording: true, submitNewStatement: true},
      links: {self: url('/explore'), about: '/c/community-strategy/about', conversation: '/c/community-strategy'},
    } as Explore})),
    http.put(url('/statements/:statementId/vote'), ({params}) => {
      answered = true;
      return HttpResponse.json({data: {statementId: Number(params.statementId), choice: 'agree', passReason: null, links: {explore: url('/explore')}}});
    }),
  );
  renderPage();
  await respond(0);
  fireEvent.click(nextButton());

  // Catches the focus falling to the page when Next statement goes away with the last card.
  await screen.findByRole('group', {name: '(conv-triad-alldone-label)'}, {timeout: 10_000});
  await waitFor(() => expect(document.getElementById(id)).toHaveFocus());
});
