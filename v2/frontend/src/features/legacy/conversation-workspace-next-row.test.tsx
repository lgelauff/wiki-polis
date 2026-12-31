/** #503: after a response, one row Reword | Next statement | Propose, with Next statement
 *  focused. One optional help card points to an available action (#750).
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

/** A deck of synthetic cards; Propose unlocks at the second response. `packAt` is the
 *  response that finishes a pack. */
function serveDeck({unlockAfter = 2, reword = true, total = STATEMENTS.length, packAt = 0} = {}) {
  let card = 0;
  const state = (): Explore => ({
    slug: 'community-strategy', title: 'Community strategy', pseudonym: 'quiet-otter',
    currentStatement: card < total ? {id: 100 + card, text: STATEMENTS[card]!, isMeta: false, isSeed: true} : null,
    progress: {completed: card, total, remaining: total - card, allDone: card === total},
    newStatement: {unlocked: card >= unlockAfter, closed: false, unlockAfter, quota: 3, used: 0, remaining: 3},
    statementChecks: [],
    capabilities: {vote: true, suggestWording: reword, submitNewStatement: true},
    links: {self: url('/explore'), about: '/c/community-strategy/about', conversation: '/c/community-strategy'},
  } as Explore);
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace})),
    http.get(url('/explore'), () => HttpResponse.json({data: state()})),
    http.put(url('/statements/:statementId/vote'), async ({params, request}) => {
      const body = await request.json() as {choice: string};
      card += 1;
      const pack = card === packAt ? {number: 1, size: packAt, next: total - card, reviewable: true} : undefined;
      return HttpResponse.json({data: {statementId: Number(params.statementId), choice: body.choice, pack, passReason: null, links: {explore: url('/explore')}}});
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

test('one tip points to each action as it becomes usable, without taking focus or writing preferences', async () => {
  serveDeck({unlockAfter: 3});
  const writes = vi.fn();
  server.use(http.put('/api/v1/feature-preferences', () => {
    writes();
    return HttpResponse.json({data: {}});
  }));
  renderPage();
  const sequence = [
    ['conv-triad-next-sub', 'middle', 'participation'],
    ['conv-triad-suggest-sub', 'start', 'statements'],
    ['conv-tip-propose', 'end', 'statements'],
  ] as const;
  for (const [index, [tip, pointer, topic]] of sequence.entries()) {
    await respond(index);
    const card = (await screen.findByText(`(${tip})`)).closest('.help-card');
    expect(card).toHaveAttribute('data-pointer', pointer);
    expect(screen.getAllByRole('switch', {name: /conv-tip-name/})).toHaveLength(1);
    expect(screen.getByRole('link', {name: /conv-tip-guide/})).toHaveAttribute('href', `/help/${topic}`);
    expect(nextButton()).toHaveFocus();
    await moveOn(index);
    expect(screen.queryByRole('switch', {name: /conv-tip-name/})).toBeNull();
  }
  await respond(3);
  expect(screen.queryByRole('switch', {name: /conv-tip-name/})).toBeNull();
  expect(writes).not.toHaveBeenCalled();
});

test.each([true, false])('an early unlock gets its own vote and a missing rewording action gets no tip (reword=%s)', async (reword) => {
  serveDeck({reword});
  renderPage();
  await respond(0);
  expect(await screen.findByText('(conv-triad-next-sub)')).toBeVisible();
  expect(screen.queryByText('(conv-tip-propose)')).toBeNull();
  await moveOn(0);
  await respond(1);
  expect(await screen.findByText('(conv-tip-propose)')).toBeVisible();
  await moveOn(1);
  await respond(2);
  if (reword) expect(await screen.findByText('(conv-triad-suggest-sub)')).toBeVisible();
  else expect(screen.queryByRole('switch', {name: /conv-tip-name/})).toBeNull();
});

test.each([
  ['on the next response', 5],
  ['in the row that is left when the deck ends there', 3],
])('a pack that finishes on the unlocking response only delays the Propose tip: it shows %s', async (_, total) => {
  serveDeck({unlockAfter: 3, packAt: 3, total});
  renderPage();
  for (const index of [0, 1]) {
    await respond(index);
    await moveOn(index);
  }
  await screen.findByText(STATEMENTS[2]!, {selector: '#statement-text'});
  clock += 5_000;
  fireEvent.click(screen.getByRole('button', {name: '(conv-vote-agree)'}));
  const next = await screen.findByRole('button', {name: /conv-pack-(next|finish)/});
  expect(screen.queryByText('(conv-tip-propose)')).toBeNull();
  fireEvent.click(next);
  if (total > 3) await respond(3);
  expect(await screen.findByText('(conv-tip-propose)')).toBeVisible();
});

test('Esc dismisses only this tip on the account and its switch restores it after a reload', async () => {
  const calls: unknown[] = [];
  let choice: boolean | null = null;
  const settings = () => HttpResponse.json({data: {nextStatementTip: {choice, default: true}}});
  server.use(
    http.get('/api/v1/feature-preferences', settings),
    http.put('/api/v1/feature-preferences', async ({request}) => {
      const body = await request.json() as {enabled: boolean};
      calls.push({body, token: request.headers.get('X-CSRFToken')});
      choice = body.enabled;
      return settings();
    }),
  );
  serveDeck();
  const page = renderPage();
  await respond(0);
  const name = '(conv-tip-name: (conv-triad-next-title))';
  const toggle = await screen.findByRole('switch', {name, checked: true});
  fireEvent.keyDown(nextButton(), {key: 'Escape'});
  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(nextButton()).toHaveFocus();
  expect(screen.queryByText('(conv-triad-next-sub)')).toBeNull();
  page.unmount();

  serveDeck();
  renderPage();
  await respond(0);
  const restored = await screen.findByRole('switch', {name, checked: false});
  expect(screen.queryByText('(conv-triad-next-sub)')).toBeNull();
  fireEvent.click(restored);
  expect(await screen.findByText('(conv-triad-next-sub)')).toBeVisible();
  expect(calls).toEqual([false, true].map((enabled) => ({
    body: {feature: 'nextStatementTip', enabled}, token: 'test-csrf-token',
  })));
});
