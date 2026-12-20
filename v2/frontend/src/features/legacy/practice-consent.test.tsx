import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {ConversationWorkspacePage} from './conversation-workspace-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

// A full page render on a busy CI runner can take over 10 s; stays below the 30 s testTimeout.
const FIRST_RENDER_WAIT = 25_000;

type Workspace = components['schemas']['ConversationWorkspace'];
type Explore = components['schemas']['ExploreState'];

const base = '/api/v1/conversations/practice';
const url = (path: string) => new URL(`${base}${path}`, globalThis.location.origin).toString();

const workspace: Workspace = {
  slug: 'practice',
  title: 'Practice',
  space: 'demo',
  status: 'open',
  descriptionHtml: null,
  outroHtml: null,
  viewer: {state: 'participant', pseudonym: 'demo-0000aaaa'},
  spaceWarning: null,
  scheduledTransition: null,
  cleanup: false,
  tabs: [{key: 'vote', label: 'Vote', dataHref: `${base}/explore`}],
  defaultTab: 'vote',
  reveal: null,
  practiceConsent: {messageKey: 'accept-consent-voucher'},
  statementContribution: {unlockAfter: 0, quota: 3, used: 0},
  capabilities: {participate: true, moderate: false},
  links: {self: `${base}/workspace`, conversation: '/c/practice', about: '/c/practice/about', join: '/accept/practice', explore: `${base}/explore`},
};

const explore = {
  slug: 'practice',
  title: 'Practice',
  pseudonym: 'demo-0000aaaa',
  currentStatement: {id: 7, text: 'Practice statement.', isMeta: false, isSeed: true},
  progress: {completed: 0, total: 2, remaining: 2, allDone: false},
  newStatement: {unlocked: false, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
  statementChecks: [],
  capabilities: {vote: true, suggestWording: true, submitNewStatement: false},
  links: {self: `${base}/explore`, about: '/c/practice/about', conversation: '/c/practice'},
} as Explore;

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/c/practice']}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <Routes><Route path="/c/:slug" element={<ConversationWorkspacePage />} /></Routes>
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('a practice vote refused for the missing tick moves the focus to the tick; ticking records it once', async () => {
  let consented = false;
  let consentPosts = 0;
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: {...workspace, practiceConsent: consented ? null : workspace.practiceConsent}})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
    http.put(url('/statements/7/vote'), () => (consented
      ? HttpResponse.json({data: {statementId: 7, choice: 'agree', passReason: null, links: {explore: `${base}/explore`}}})
      : HttpResponse.json({error: {code: 'consent_required', message: 'Tick the consent box before you take part.'}}, {status: 409}))),
    http.post(url('/practice-consent'), async ({request}) => {
      expect(await request.json()).toEqual({consent: true});
      consentPosts += 1;
      consented = true;
      return HttpResponse.json({data: {slug: 'practice', recorded: true, links: {conversation: '/c/practice'}}});
    }),
  );
  renderPage();

  const tick = await screen.findByRole('checkbox', {name: testMessages['accept-consent-voucher']!}, {timeout: FIRST_RENDER_WAIT});
  expect(tick).not.toBeChecked();
  const section = screen.getByRole('region', {name: testMessages['accept-privacy-heading']!});
  expect(section).toContainElement(tick);
  // The CC0 link and the privacy-policy link of the join page (#659), both in a new tab.
  const links = within(section).getAllByRole('link');
  expect(links.map((link) => link.getAttribute('href'))).toEqual(['https://creativecommons.org/publicdomain/zero/1.0/', '/privacy']);
  expect(links[1]).toHaveTextContent(testMessages['base-privacy-link']!);
  expect(links[1]).toHaveAttribute('target', '_blank');
  expect(tick).not.toHaveAttribute('aria-describedby');

  const agree = screen.getByRole('button', {name: 'Agree'});
  agree.focus();
  fireEvent.click(agree);
  await waitFor(() => expect(tick).toHaveFocus());
  // The refusal says what to do, in place of the generic "try again".
  expect(screen.getByRole('alert')).toHaveTextContent(testMessages['conv-consent-needed']!);
  // The focus is on the tick, so the tick itself carries the reason for a screen reader (#659).
  expect(tick).toHaveAccessibleDescription(testMessages['conv-consent-needed']!);
  expect(section).toHaveTextContent(testMessages['conv-consent-needed']!);

  fireEvent.click(tick);
  await waitFor(() => expect(screen.queryByRole('checkbox', {name: testMessages['accept-consent-voucher']!})).toBeNull());
  expect(consentPosts).toBe(1);
  // Once ticked, the refusal does not stay on screen.
  await waitFor(() => expect(screen.queryByText(testMessages['conv-consent-needed']!)).toBeNull());
  // Once the tick is saved, the focus goes back to the vote that was refused, not to the page.
  await waitFor(() => expect(screen.getByRole('button', {name: 'Agree'})).toHaveFocus());

  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  expect(await screen.findByText(/Your response: Agree/)).toBeVisible();
});

test('a practice participant with a Wikimedia account sees the join-page consent text', async () => {
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: {...workspace, practiceConsent: {messageKey: 'accept-consent'}}})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
  );
  renderPage();
  expect(await screen.findByRole('checkbox', {name: testMessages['accept-consent']!}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
});

test('no tick once the consent is recorded, and none in a real consultation', async () => {
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: {...workspace, practiceConsent: null}})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
  );
  renderPage();
  await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT});
  expect(screen.queryByRole('checkbox')).toBeNull();
});

test('a failed save leaves the box unticked with an error', async () => {
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
    http.post(url('/practice-consent'), () => HttpResponse.json({error: {code: 'server_error', message: 'x'}}, {status: 500})),
  );
  renderPage();
  const tick = await screen.findByRole('checkbox', {name: testMessages['accept-consent-voucher']!}, {timeout: FIRST_RENDER_WAIT});
  fireEvent.click(tick);
  expect(await screen.findByText(testMessages['conv-practice-consent-error']!)).toBeVisible();
  expect(tick).not.toBeChecked();
});

test('ticking first, before any refusal, leaves the focus on the page, not on <body>', async () => {
  let consented = false;
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: {...workspace, practiceConsent: consented ? null : workspace.practiceConsent}})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
    http.post(url('/practice-consent'), () => {
      consented = true;
      return HttpResponse.json({data: {slug: 'practice', recorded: true, links: {conversation: '/c/practice'}}});
    }),
  );
  renderPage();
  const tick = await screen.findByRole('checkbox', {name: testMessages['accept-consent-voucher']!}, {timeout: FIRST_RENDER_WAIT});
  tick.focus();
  fireEvent.click(tick);
  await waitFor(() => expect(screen.queryByRole('checkbox')).toBeNull());
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
});

test('a tab whose cached workspace asks for no tick shows it once a write is refused for it', async () => {
  let workspaceReads = 0;
  server.use(
    http.get(url('/workspace'), () => {
      workspaceReads += 1;
      // The first read predates the change (another tab signed in as someone else, say).
      return HttpResponse.json({data: {...workspace, practiceConsent: workspaceReads === 1 ? null : workspace.practiceConsent}});
    }),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
    http.put(url('/statements/7/vote'), () => HttpResponse.json(
      {error: {code: 'consent_required', message: 'Tick the consent box before you take part.'}}, {status: 409},
    )),
  );
  renderPage();
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT}));
  expect(await screen.findByRole('checkbox', {name: testMessages['accept-consent-voucher']!})).toBeVisible();
});
