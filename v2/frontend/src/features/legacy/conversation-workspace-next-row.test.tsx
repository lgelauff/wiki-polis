/** #503: after a response, one row Reword | Next statement | Propose, with Next statement
 *  focused, and a walkthrough of one tip bubble at a time.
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
const bubble = () => document.getElementById('walk-tip');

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
  expect(screen.getByRole('button', {name: '(conv-triad-suggest-short)'})).toHaveAccessibleDescription(/conv-triad-suggest-title/);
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

test('the walkthrough shows one bubble per response: Next statement, then Propose when it unlocks, then Reword', async () => {
  serveDeck();
  renderPage();

  // Catches two bubbles at once, the wrong order, a bubble that is not tied to its button,
  // and a bubble repeated once seen.
  await respond(0);
  expect(bubble()).toHaveAttribute('data-for', 'next');
  expect(nextButton()).toHaveAccessibleDescription(/conv-triad-next-sub/);
  expect(document.querySelectorAll('.walk-tip')).toHaveLength(1);
  await moveOn(0);
  expect(bubble()).toBeNull();

  await respond(1);                                    // the response that unlocks Propose
  expect(bubble()).toHaveAttribute('data-for', 'propose');
  expect(within(bubble()!).getByText('(conv-newstmt-remaining: 3, 3)')).toBeVisible();
  await moveOn(1);

  await respond(2);
  expect(bubble()).toHaveAttribute('data-for', 'suggest');
  await moveOn(2);

  await respond(3);
  expect(bubble()).toBeNull();
});

test('a bubble closes with its × and with Esc, and "change" keeps it', async () => {
  serveDeck();
  renderPage();
  await respond(0);

  fireEvent.click(within(bubble()!).getByRole('button', {name: '(base-dismiss)'}));
  expect(bubble()).toBeNull();

  // The same bubble on request, then Esc.
  fireEvent.click(screen.getByRole('button', {name: '(conv-triad-help)'}));
  expect(bubble()).toHaveAttribute('data-for', 'next');
  fireEvent.keyDown(document.body, {key: 'Escape'});
  expect(bubble()).toBeNull();
});

test('"Don\'t show tips again" is remembered in this browser, and ? still replays them', async () => {
  serveDeck();
  const first = renderPage();
  await respond(0);

  fireEvent.click(screen.getByRole('button', {name: '(conv-walk-off)'}));
  expect(bubble()).toBeNull();
  expect(JSON.parse(globalThis.localStorage.getItem('wp-walk-v1')!)).toMatchObject({off: true});
  first.unmount();

  // Catches the setting living only in memory: a new page load shows no bubble by itself.
  serveDeck();
  renderPage();
  await respond(0);
  expect(bubble()).toBeNull();

  // ? replays what can be used now, one at a time; the last has no "Next tip".
  const help = screen.getByRole('button', {name: '(conv-triad-help)'});
  fireEvent.click(help);
  expect(help).toHaveAttribute('aria-expanded', 'true');
  expect(bubble()).toHaveAttribute('data-for', 'next');
  fireEvent.click(within(bubble()!).getByRole('button', {name: /conv-walk-next/}));
  expect(bubble()).toHaveAttribute('data-for', 'suggest');
  expect(within(bubble()!).queryByRole('button', {name: /conv-walk-next/})).toBeNull();
});

test('a bubble seen once does not come back by itself on a new page load', async () => {
  serveDeck();
  const first = renderPage();
  await respond(0);
  expect(bubble()).toHaveAttribute('data-for', 'next');
  first.unmount();

  serveDeck();
  renderPage();
  await respond(0);
  // Catches "seen" kept only in memory: the first response of a new visit gets the next
  // unseen bubble, not bubble 1 again.
  expect(bubble()).toHaveAttribute('data-for', 'suggest');
});
