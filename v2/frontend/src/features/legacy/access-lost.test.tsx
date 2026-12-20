import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {expect, test} from 'vitest';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {accessLostRefusalCopy} from './access-lost';
import {ConversationWorkspacePage} from './conversation-workspace-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';

// A full page render on a busy CI runner can take over 10 s; stays below the 30 s testTimeout.
const FIRST_RENDER_WAIT = 25_000;

type Workspace = components['schemas']['ConversationWorkspace'];
type Explore = components['schemas']['ExploreState'];
type AccessLost = components['schemas']['ConversationWorkspaceAccessLost'];

const url = (path: string) => new URL(`/api/v1/conversations/lost-access${path}`, globalThis.location.origin).toString();
const REQUEST_TEXT = 'Write to the organizers on the project talk page.';

const INVITE_LOST: AccessLost = {gatingType: 'invite_only', reason: 'access-invite-required', requestText: REQUEST_TEXT};
const WIKI_LOST: AccessLost = {gatingType: 'wiki_based', reason: 'access-wiki-ineligible', requestText: null};

const workspace = (accessLost: AccessLost | null): Workspace => ({
  slug: 'lost-access',
  title: 'Lost access',
  space: 'real',
  status: 'open',
  descriptionHtml: '<p>What this consultation is about.</p>',
  outroHtml: null,
  viewer: {state: 'participant', pseudonym: 'quiet-heron'},
  spaceWarning: null,
  scheduledTransition: null,
  cleanup: false,
  tabs: [{key: 'vote', label: 'Vote', dataHref: '/api/v1/conversations/lost-access/explore'}],
  defaultTab: 'vote',
  reveal: null,
  practiceConsent: null,
  accessLost,
  statementContribution: {unlockAfter: 0, quota: 3, used: 0},
  capabilities: {participate: accessLost === null, moderate: false},
  links: {
    self: '/api/v1/conversations/lost-access/workspace',
    conversation: '/c/lost-access',
    about: '/c/lost-access/about',
    join: '/accept/lost-access',
    explore: '/api/v1/conversations/lost-access/explore',
  },
});

const explore = {
  slug: 'lost-access',
  title: 'Lost access',
  pseudonym: 'quiet-heron',
  currentStatement: {id: 7, text: 'A statement to read.', isMeta: false, isSeed: false},
  progress: {completed: 12, total: 13, remaining: 1, allDone: false},
  newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
  statementChecks: [],
  capabilities: {vote: true, suggestWording: true, submitNewStatement: true},
  links: {self: '/api/v1/conversations/lost-access/explore', about: '/c/lost-access/about', conversation: '/c/lost-access'},
} as Explore;

/** The shared refusal for an action by someone who joined and lost access (#405). */
function accessLostRefusal(accessLost: AccessLost) {
  return HttpResponse.json({error: {
    code: 'access_required', message: 'Server-side English that must not reach the page.',
    details: {
      slug: 'lost-access', title: 'Lost access', gatingType: accessLost.gatingType, viewer: 'access_lost',
      certainty: 'known', reason: accessLost.reason, loginOptions: [], sharedResults: [],
    },
  }}, {status: 403});
}

function serve(accessLost: AccessLost | null) {
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace(accessLost)})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
  );
}

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/c/lost-access']}>
        <Suspense fallback={null}>
          <MessageProvider locale="qqx">
            <Routes><Route path="/c/:slug" element={<ConversationWorkspacePage />} /></Routes>
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test.each([
  ['invite_only', INVITE_LOST, 'forbidden-lost-invite-heading', 'forbidden-lost-invite-body'],
  ['wiki_based', WIKI_LOST, 'forbidden-lost-heading', 'forbidden-lost-body'],
] as const)('a participant who lost access (%s) reads the process under the notice', async (_type, accessLost, heading, body) => {
  serve(accessLost);
  renderPage();

  const notice = await screen.findByRole('region', {name: `(${heading})`}, {timeout: FIRST_RENDER_WAIT});
  expect(notice).toHaveTextContent(`(${body}: Lost access)`);
  expect(notice).toHaveTextContent('(conv-access-lost-kept)');
  // The organizers' "How to ask for access" text, as they wrote it, only when there is one.
  if (accessLost.requestText) {
    expect(notice).toHaveTextContent('(conv-access-lost-ask-heading)');
    expect(notice).toHaveTextContent(REQUEST_TEXT);
  } else {
    expect(notice).not.toHaveTextContent('(conv-access-lost-ask-heading)');
  }
  // The process itself still reads: introduction and the current statement.
  expect(screen.getByText('What this consultation is about.')).toBeVisible();
  expect(await screen.findByText('A statement to read.', {selector: '#statement-text'})).toBeVisible();
});

test('a participant with access sees no access-lost notice', async () => {
  serve(null);
  renderPage();

  await screen.findByText('A statement to read.', {selector: '#statement-text'}, {timeout: FIRST_RENDER_WAIT});
  expect(document.getElementById('access-lost-notice')).toBeNull();
});

test('a statement refused for lost access keeps the typed text and says why', async () => {
  serve(INVITE_LOST);
  server.use(http.post(url('/statements'), () => accessLostRefusal(INVITE_LOST)));
  server.use(http.put(url('/statements/7/vote'), () => HttpResponse.json({data: {
    statementId: 7, choice: 'agree', passReason: null, links: {explore: '/api/v1/conversations/lost-access/explore'},
  }})));
  renderPage();

  // Propose is in the row a response opens (#503).
  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT}));
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}));
  const field = document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!;
  fireEvent.change(field, {target: {value: 'A new angle I typed.'}});
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));

  const alert = await screen.findByText('(conv-access-lost-refused-invite)');
  expect(alert).toHaveAttribute('role', 'alert');
  expect(document.querySelector('.v2-composer-textarea')).toHaveValue('A new angle I typed.');
  expect(document.body).not.toHaveTextContent('Server-side English');
});

test('a vote refused for lost access says why inline', async () => {
  serve(WIKI_LOST);
  server.use(http.put(url('/statements/7/vote'), () => accessLostRefusal(WIKI_LOST)));
  renderPage();

  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT}));

  expect(await screen.findByText('(conv-access-lost-refused)')).toBeVisible();
  expect(screen.queryByText('(conv-err-submit-vote)')).toBeNull();
});

test('a vote refused for access lost mid-session brings the notice without a reload', async () => {
  // The page loaded while the person still had access; the server now refuses the vote.
  let lost = false;
  server.use(
    http.get(url('/workspace'), () => HttpResponse.json({data: workspace(lost ? WIKI_LOST : null)})),
    http.get(url('/explore'), () => HttpResponse.json({data: explore})),
    http.put(url('/statements/7/vote'), () => {
      lost = true;
      return accessLostRefusal(WIKI_LOST);
    }),
  );
  renderPage();

  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT}));
  expect(document.getElementById('access-lost-notice')).toBeNull();

  const notice = await screen.findByRole('region', {name: '(forbidden-lost-heading)'}, {timeout: 10_000});
  expect(notice).toHaveTextContent('(forbidden-lost-body: Lost access)');
  expect(screen.getByText('(conv-access-lost-refused)')).toBeVisible();
});

test.each([
  ['with access, the Agree button takes the focus', null, true],
  ['after access was lost, no vote button takes the focus', WIKI_LOST, false],
] as const)('%s', async (_case, accessLost, focused) => {
  serve(accessLost);
  renderPage();

  const agree = await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT});
  if (focused) {
    expect(agree).toHaveFocus();
  } else {
    // The notice is met first: no vote button holds the focus.
    expect(document.activeElement?.closest('#vote-choice-row')).toBeNull();
  }
});

test('only a refusal for lost access gets the access-lost copy', () => {
  const msg = (key: string) => `(${key})`;
  const refusal = (viewer: string, reason: string) => new ApiContractError(
    'refused', 'access_required', {viewer, reason, certainty: 'known'},
  );

  expect(accessLostRefusalCopy(msg, refusal('access_lost', 'access-invite-required'))).toBe('(conv-access-lost-refused-invite)');
  expect(accessLostRefusalCopy(msg, refusal('access_lost', 'access-wiki-ineligible'))).toBe('(conv-access-lost-refused)');
  expect(accessLostRefusalCopy(msg, refusal('refused', 'access-invite-required'))).toBeNull();
  expect(accessLostRefusalCopy(msg, new ApiContractError('banned', 'forbidden'))).toBeNull();
});
