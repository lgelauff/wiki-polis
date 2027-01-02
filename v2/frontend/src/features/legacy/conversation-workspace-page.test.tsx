import {Suspense} from 'react';
import {onlineManager, QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import {exploreStateQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {ConversationWorkspacePage, VOTE_KEY_GUARD_MS} from './conversation-workspace-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

// A full page render on a busy CI runner can take over 10 s; stays below the 30 s testTimeout.
const FIRST_RENDER_WAIT = 25_000;

type Workspace = components['schemas']['ConversationWorkspace'];
type Explore = components['schemas']['ExploreState'];

const WORKSPACE_URL = new URL('/api/v1/conversations/community-strategy/workspace', globalThis.location.origin).toString();
const EXPLORE_URL = new URL('/api/v1/conversations/community-strategy/explore', globalThis.location.origin).toString();
const STATEMENTS_URL = new URL('/api/v1/conversations/community-strategy/statements', globalThis.location.origin).toString();
const I18N_URL = new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString();

/** An open real-space consultation on the voting tab, with the space warning and a
 *  scheduled phase change showing. Between them these cover plain labels, an aria-label,
 *  an aria-valuetext built from two numbers, a parameterised sentence with inline markup,
 *  and the document title. */
const workspace: Workspace = {
  slug: 'community-strategy',
  title: 'Community strategy',
  space: 'real',
  status: 'open',
  descriptionHtml: '<p>Shape the future together.</p>',
  outroHtml: null,
  viewer: {state: 'participant', pseudonym: 'quiet-otter'},
  spaceWarning: 'real',
  scheduledTransition: {at: '2026-08-02T09:30:00Z', target: 'argument_mapping', targetLabel: 'Arguments'},
  cleanup: false,
  tabs: [{key: 'vote', label: 'Vote', dataHref: '/api/v1/conversations/community-strategy/explore'}],
  defaultTab: 'vote',
  reveal: null,
  statementContribution: {unlockAfter: 0, quota: 3, used: 0},
  capabilities: {participate: true, moderate: false},
  links: {
    self: '/api/v1/conversations/community-strategy/workspace',
    conversation: '/c/community-strategy',
    about: '/c/community-strategy/about',
    join: '/accept/community-strategy',
    explore: '/api/v1/conversations/community-strategy/explore',
  },
};

/** Closed, with the identity-reveal window open: the two sentences that interpolate a
 *  pseudonym and a date, plus the countdown line and its plural day counts. */
const closedWorkspace: Workspace = {
  ...workspace,
  status: 'closed',
  spaceWarning: null,
  scheduledTransition: null,
  tabs: [],
  reveal: {
    state: 'open', pseudonym: 'quiet-otter',
    closedAt: '2026-07-01T12:00:00Z', opensAt: '2026-08-01T12:00:00Z', closesAt: '2026-09-01T12:00:00Z',
    daysRemaining: 30, cooldownDays: 31, windowDays: 1, countdownTargetAt: '2126-09-01T12:00:00Z',
  },
};

const explore = {
  slug: 'community-strategy',
  title: 'Community strategy',
  pseudonym: 'quiet-otter',
  currentStatement: {id: 12, text: 'Our movement should invest more in shared technical infrastructure.', isMeta: false, isSeed: true},
  progress: {completed: 3, total: 12, remaining: 9, allDone: false},
  newStatement: {unlocked: false, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
  statementChecks: [],
  capabilities: {vote: true, suggestWording: true, submitNewStatement: true},
  links: {
    self: '/api/v1/conversations/community-strategy/explore',
    about: '/c/community-strategy/about',
    conversation: '/c/community-strategy',
    arguments: '/c/community-strategy#tab-arguments',
  },
} as Explore;

/** The page reads its slug from the route, so this mounts just that route rather than
 *  booting the whole app through <App/>, which destabilises the neighbouring tests. The
 *  locale is passed straight to the provider, so `qqx` is set here rather than in the URL. */
function renderWorkspace(locale = 'en', client = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/c/community-strategy']}>
        <Suspense fallback={null}>
          <MessageProvider locale={locale}>
            <Routes><Route path="/c/:slug" element={<ConversationWorkspacePage />} /></Routes>
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const VOTE_URL = new URL('/api/v1/conversations/community-strategy/statements/:statementId/vote', globalThis.location.origin).toString();

/** Propose unlocks at five responses here, so one response after the three already given
 *  leaves it locked with one to go. */
const oneMoreAfterResponse = {...explore, newStatement: {...explore.newStatement, unlockAfter: 5}} as Explore;

function serve(payload: Workspace, state: Explore = explore) {
  server.use(
    http.get(WORKSPACE_URL, () => HttpResponse.json({data: payload})),
    http.get(EXPLORE_URL, () => HttpResponse.json({data: state})),
    http.put(VOTE_URL, async ({params, request}) => HttpResponse.json({data: {
      statementId: Number(params.statementId), choice: ((await request.json()) as {choice: string}).choice,
      passReason: null, links: {explore: EXPLORE_URL},
    }})),
  );
}

test('phase tabs keep their names and a single keyboard stop', async () => {
  serve({...workspace, tabs: [...workspace.tabs, {key: 'arguments', label: 'Arguments', dataHref: '/arguments'}]});
  renderWorkspace();
  const tabs = await screen.findAllByRole('tab');
  expect(tabs.map(tab => tab.tabIndex)).toEqual([0, -1]);
  expect(tabs[1]).toHaveAccessibleName('Arguments');
  expect(tabs[1]!.querySelector('.phase-symbol--arguments')).toHaveAttribute('aria-hidden', 'true');
  expect(tabs[0]!.querySelector('.phase-symbol--explore')).not.toBeNull();
  expect(tabs[0]!.querySelector('[tabindex]')).toBeNull();
});

test('renders the voting workspace from the catalogue English', async () => {
  serve(workspace, oneMoreAfterResponse);
  renderWorkspace();

  expect(await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.getByRole('button', {name: 'Disagree'})).toBeVisible();
  expect(screen.getByRole('progressbar', {name: 'Statements you have responded to'}))
    .toHaveAttribute('aria-valuetext', 'You have responded to 3 of 12 statements');
  // Before a response there is no row of next steps (#503).
  expect(screen.queryByText('What now?')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  expect(await screen.findByText('Unlocks after 1 more response')).toBeVisible();
  expect(screen.getByText('What now?')).toBeVisible();
  expect(screen.getByRole('navigation', {name: 'Conversation context'})).toBeVisible();
  // Inline markup in a catalogue message stays markup rather than being escaped into text.
  const warning = screen.getByRole('alert');
  expect(within(warning).getByText('Live consultation.').tagName).toBe('STRONG');
  expect(warning).toHaveTextContent('These are active consultation processes with real responses.');
  // A sentence whose two values are an interface label and a <time> element.
  expect(document.querySelector('.output-context p')?.textContent)
    .toBe('Next: Arguments on 2 Aug 2026, 09:30 UTC.');
  expect(document.querySelector('.output-context time'))
    .toHaveAttribute('title', 'Shown in your local timezone');
  // The document title is an interface frame around an untranslated content value.
  expect(document.title).toBe('Community strategy — Proto');
  // Participant- and organizer-authored content is never routed through the catalogue.
  expect(document.querySelector('#statement-text')?.textContent)
    .toBe('Our movement should invest more in shared technical infrastructure.');
  expect(screen.getByText('Shape the future together.')).toBeVisible();
});

test.each(['Agree', 'Pass', 'Disagree'])('flagging unclear wording after %s sends only a flag', async label => {
  const flags: unknown[] = [];
  const votes: unknown[] = [];
  serve(workspace);
  server.use(
    http.put(VOTE_URL, async ({request}) => {
      const body = await request.json() as {choice: string};
      votes.push(body);
      return HttpResponse.json({data: {statementId: 12, choice: body.choice, passReason: null}});
    }),
    http.post(new URL('/api/v1/conversations/community-strategy/flags', globalThis.location.origin).toString(),
      async ({request}) => {
        flags.push(await request.json());
        return HttpResponse.json({data: {created: true}}, {status: 201});
      }),
  );
  renderWorkspace();
  fireEvent.click(await screen.findByRole('button', {name: label}, {timeout: FIRST_RENDER_WAIT}));
  const shortcut = await screen.findByRole('button', {name: 'Tell a moderator this statement is unclear'});
  expect(flags).toEqual([]);
  fireEvent.click(shortcut);
  expect(await screen.findByText(testMessages['conv-flag-thanks']!)).toBeVisible();
  expect(flags).toEqual([{contentType: 'statement', targetId: 12, category: 'unclear'}]);
  expect(votes).toEqual([{choice: label.toLowerCase()}]);
  expect(screen.getByText('Your response: ' + label)).toBeVisible();
});

test('renders the closed workspace from parameterised sentences', async () => {
  serve(closedWorkspace);
  renderWorkspace();

  await screen.findByText(/This consultation closed on/, {}, {timeout: FIRST_RENDER_WAIT});
  // Each of these was a fragment joined around a value in JSX; they are single messages now.
  expect(document.querySelector('.landing-section > .muted')?.textContent).toBe(
    'This consultation closed on 1 Jul 2026. Your responses were recorded under your pseudonym,'
    + ' and for a limited time you can choose to link your Wikimedia username to it.'
    + ' Linking cannot be undone.',
  );
  expect(document.querySelector('.reveal-callout-text')?.textContent).toBe(
    'Your participation is recorded under pseudonym quiet-otter, and you can now link your Wikimedia username to it.',
  );
  expect(document.querySelector('.reveal-deadline')?.textContent)
    .toMatch(/^Username linking closes in .+ — once you link, it is permanent and cannot be undone\.$/);
  // The counts either side of the countdown drive their own plurals independently.
  expect(screen.getByText(/Closed — you cannot link your username for 31 days/)).toBeVisible();
  expect(screen.getByText(/Opens — 1 day to link your Wikimedia username/)).toBeVisible();
  expect(screen.getByText('quiet-otter').tagName).toBe('STRONG');
});

test('a participant who has linked their identity sees no countdown', async () => {
  serve({...closedWorkspace, reveal: {...closedWorkspace.reveal!, state: 'revealed'}});
  renderWorkspace();

  await screen.findByText(/You linked your identity/, {}, {timeout: FIRST_RENDER_WAIT});
  // Catches a "Linking closes in …" line under the confirmation. The window's end no longer
  // concerns someone who has linked, even while a closing date is still sent.
  expect(document.querySelector('.reveal-deadline')).toBeNull();
});

test('renders workspace text from the catalogue, not from source literals', async () => {
  // Non-vacuity: serve deliberately different English for keys covering distinct
  // mechanisms -- plain text, an aria-label, an aria-valuetext with two parameters, a
  // plural, a sentence with an interpolated value inside inline markup, and the document
  // title. None of these assertions can pass against a hardcoded literal.
  server.use(http.get(I18N_URL, () => HttpResponse.json({
    ...testMessages,
    'conv-vote-agree': 'CATALOGUE AGREE',
    'conv-crumb-aria': 'CATALOGUE BREADCRUMB',
    'conv-vote-progress-valuetext': '$1 done, $2 in all',
    'conv-newstmt-unlocks-more': 'after $1 further {{PLURAL:$1|ballot|ballots}}',
    'conv-space-warn-live-label': 'CATALOGUE LEAD.',
    'conv-scheduled-transition': 'Then <em>$1</em> at $2, catalogue-side.',
    'conv-doc-title': 'Workspace for $1',
  })));
  serve(workspace, oneMoreAfterResponse);
  renderWorkspace();

  expect(await screen.findByRole('button', {name: 'CATALOGUE AGREE'}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.getByRole('navigation', {name: 'CATALOGUE BREADCRUMB'})).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '3 done, 12 in all');
  fireEvent.click(screen.getByRole('button', {name: 'CATALOGUE AGREE'}));
  expect(await screen.findByText('after 1 further ballot')).toBeVisible();
  expect(within(screen.getByRole('alert')).getByText('CATALOGUE LEAD.').tagName).toBe('STRONG');
  expect(document.querySelector('.output-context em')?.textContent).toBe('Arguments');
  expect(document.querySelector('.output-context p')?.textContent)
    .toBe('Then Arguments at 2 Aug 2026, 09:30 UTC, catalogue-side.');
  expect(document.title).toBe('Workspace for Community strategy');
  expect(screen.queryByRole('button', {name: 'Agree'})).not.toBeInTheDocument();
  expect(screen.queryByText('Unlocks after 1 more response')).not.toBeInTheDocument();
  expect(screen.queryByText('Live consultation.')).not.toBeInTheDocument();
});

test('keeps the real-space and demo-space ballot warnings in separate messages', async () => {
  // The one string on this screen that tells a participant whether their responses count.
  // Swapping the demo message must not be able to change what the real one says.
  server.use(http.get(I18N_URL, () => HttpResponse.json({
    ...testMessages,
    'conv-space-warn-demo-label': 'CHANGED DEMO LEAD.',
    'conv-space-warn-demo-body': 'CHANGED DEMO BODY.',
  })));
  serve(workspace);
  renderWorkspace();

  const warning = await screen.findByRole('alert', {}, {timeout: FIRST_RENDER_WAIT});
  expect(warning).toHaveTextContent('Live consultation. These are active consultation processes with real responses.');
  expect(warning).not.toHaveTextContent('CHANGED DEMO');
});

/** English no catalogue message contains, standing in for the server's developer-facing
 *  `message`. Rule 4 of `plan_i18n.md`: the page must never show it. */
const SERVER_ENGLISH = 'Server-side English that must not reach the page.';

/** Opens the new-statement composer under qqx and submits it into an API error. */
async function submitFailingStatement(code: string, status: number) {
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    statementChecks: [],
  });
  server.use(http.post(STATEMENTS_URL, () => HttpResponse.json(
    {error: {code, message: SERVER_ENGLISH}}, {status},
  )));
  renderWorkspace('qqx');

  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  fireEvent.change(document.querySelector('.v2-composer-textarea')!, {target: {value: 'A new angle.'}});
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));
}

test.each([
  ['statement_quota_exceeded', 409, 'conv-err-proposal-limit'],
  ['new_statements_closed', 409, 'conv-err-new-statements-closed'],
  ['unknown_parent_statement', 400, 'conv-err-original-unavailable'],
  ['statement_exists', 409, 'conv-err-statement-exists'],
  ['command_outcome_unknown', 502, 'conv-err-outcome-unknown'],
  ['idempotency_conflict', 409, 'conv-err-outcome-unknown'],
  ['upstream_unavailable', 502, 'conv-err-submit-statement'],
  ['validation_failed', 400, 'conv-err-submit-statement'],
  ['rate_limited', 429, 'conv-err-submit-statement'],
  ['conflict', 409, 'conv-err-submissions-closed'],
  ['forbidden', 403, 'conv-err-submissions-closed'],
  ['unauthorized', 401, 'common-err-nologin'],
] as const)(
  'a %s from the statement composer shows catalogue copy, not the server message',
  async (code, status, key) => {
    await submitFailingStatement(code, status);

    // Catches the server's English reaching the participant, and a code falling to the wrong
    // message: an unknown outcome read as a plain failure invites a duplicate statement.
    const alert = await screen.findByText(`(${key})`);
    expect(alert).toHaveAttribute('role', 'alert');
    expect(document.body).not.toHaveTextContent(SERVER_ENGLISH);
  },
);

test('a statement on its way cannot be cancelled, so its failure shows next to the typed text', async () => {
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
  });
  let answer = () => {};
  const answered = new Promise<void>((resolve) => { answer = resolve; });
  server.use(http.post(STATEMENTS_URL, async () => {
    await answered;
    return HttpResponse.json({error: {code: 'upstream_unavailable', message: SERVER_ENGLISH}}, {status: 502});
  }));
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  const field = document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!;
  const cancel = screen.getByRole('button', {name: '(common-cancel)'});
  fireEvent.change(field, {target: {value: 'A new angle.'}});
  expect(cancel).toBeEnabled();
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));

  await waitFor(() => expect(cancel).toBeDisabled());
  fireEvent.click(cancel);
  expect(field).toBeInTheDocument();
  answer();
  expect(await screen.findByText('(conv-err-submit-statement)')).toBeVisible();
  expect(field).toHaveValue('A new angle.');
  expect(cancel).toBeEnabled();
});

test('a statement over 280 characters is kept in full and waits at Submit until it fits', async () => {
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    statementChecks: [],
  });
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  const field = document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!;
  const submit = screen.getByRole('button', {name: '(conv-composer-submit-first)'});

  // Catches the browser cutting pasted text silently (#558, seen live: statements ended
  // mid-word): a `maxlength` drops the rest before the counter or the server can see it.
  expect(field).not.toHaveAttribute('maxlength');
  const over = 'x'.repeat(292);
  fireEvent.change(field, {target: {value: over}});
  expect(field).toHaveValue(over);
  expect(submit).toBeDisabled();
  expect(field).toHaveAttribute('aria-invalid', 'true');
  const feedback = field.nextElementSibling!;
  expect(feedback).toHaveClass('statement-feedback');
  expect(feedback.querySelector('#composer-newstmt-count [aria-live="polite"]'))
    .toHaveTextContent('(conv-composer-over-limit: 12)');
  expect(field.getAttribute('aria-describedby')?.split(' ')).toEqual(['composer-newstmt-helper', 'composer-newstmt-count']);

  fireEvent.change(field, {target: {value: over.slice(12)}});
  expect(submit).toBeEnabled();
  expect(field).not.toHaveAttribute('aria-invalid');
  expect(field.getAttribute('aria-describedby')).toBe('composer-newstmt-helper');
});

test.each([
  ['statement_exists', 409, 'true'],
  ['statement_quota_exceeded', 409, null],
] as const)(
  'a %s error is tied to the composer field for assistive technology',
  async (code, status, invalid) => {
    await submitFailingStatement(code, status);
    const message = await screen.findByText(/^\(conv-err-/);
    const field = document.querySelector('.v2-composer-textarea')!;

    // Catches an error a screen reader announces once and then loses: the field it is about
    // must point at it, and only a rejection of the text itself marks the text invalid.
    expect(message).toHaveAttribute('id', 'composer-newstmt-error');
    expect(message).toHaveClass('error');
    expect(field.getAttribute('aria-describedby')?.split(' ')).toEqual(['composer-newstmt-helper', 'composer-newstmt-error']);
    expect(field.getAttribute('aria-invalid')).toBe(invalid);
  },
);

test.each([
  ['not_found', 404, 'errorpage-404-title', 'errorpage-404-message'],
  ['forbidden', 403, 'conv-unavailable-heading', 'conv-unavailable-body'],
] as const)(
  'a workspace that fails with %s explains itself from the catalogue',
  async (code, status, heading, key) => {
    server.use(http.get(WORKSPACE_URL, () => HttpResponse.json(
      {error: {code, message: SERVER_ENGLISH}}, {status},
    )));
    renderWorkspace('qqx');

    // Catches the server's English under the heading, which a Dutch reader cannot read.
    // A consultation that does not exist is not "unavailable": the heading says so too.
    await screen.findByRole('heading', {name: `(${heading})`}, {timeout: FIRST_RENDER_WAIT});
    expect(screen.getByText(`(${key})`)).toBeVisible();
    expect(document.body).not.toHaveTextContent(SERVER_ENGLISH);
  },
);

/** The 403 the workspace returns for a voucher-gated consultation. */
function serveVoucherRefusal(details: Record<string, unknown>) {
  server.use(http.get(WORKSPACE_URL, () => HttpResponse.json({error: {
    code: 'access_required',
    message: 'Access to this consultation is required.',
    details: {
      slug: 'community-strategy', title: 'Community strategy', gatingType: 'voucher',
      viewer: 'logged_out', certainty: 'known', reason: null, loginOptions: [], sharedResults: [],
      ...details,
    },
  }}, {status: 403})));
}

test('a voucher consultation points a visitor at the voucher page, not at invitations', async () => {
  serveVoucherRefusal({});
  renderWorkspace();

  // Catches every refusal reading as a missing invitation, which leaves a voucher holder with
  // no way to find where the code goes.
  expect(await screen.findByRole('heading', {name: testMessages['forbidden-voucher-heading']!}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['forbidden-invite-heading']!)).toBeNull();
  expect(screen.getByRole('link', {name: testMessages['forbidden-voucher-link']!}))
    .toHaveAttribute('href', '/c/community-strategy/v');
});

test('a voucher account on another consultation is told so, with no code entry', async () => {
  serveVoucherRefusal({gatingType: null, viewer: 'refused', reason: 'access-voucher-other'});
  renderWorkspace();

  expect(await screen.findByRole('heading', {name: testMessages['forbidden-voucher-other-heading']!}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByRole('link', {name: testMessages['forbidden-voucher-link']!})).toBeNull();
});

test('a revoked voucher reads as access withdrawn', async () => {
  serveVoucherRefusal({viewer: 'access_lost', reason: 'access-voucher-revoked'});
  renderWorkspace();

  expect(await screen.findByRole('heading', {name: testMessages['forbidden-lost-voucher-heading']!}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByRole('link', {name: testMessages['forbidden-voucher-link']!})).toBeNull();
});

test.each([
  ['refused', 'known', 'forbidden-access-heading', 'forbidden-access-body'],
  ['access_lost', 'known', 'forbidden-lost-heading', 'forbidden-lost-body'],
  ['refused', 'temporary', 'forbidden-unconfirmed-heading', 'forbidden-unconfirmed-temporary'],
  ['refused', 'inconclusive', 'forbidden-unconfirmed-heading', 'forbidden-unconfirmed-inconclusive'],
] as const)(
  'a wiki-based refusal (%s, %s) uses the general copy, never the invitation copy',
  async (viewer, certainty, heading, body) => {
    serveVoucherRefusal({
      gatingType: 'wiki_based', viewer, certainty,
      reason: certainty === 'known' ? 'access-wiki-ineligible' : 'access-could-not-confirm',
    });
    renderWorkspace('qqx');

    // Catches a wiki-based refusal reading as "you are not invited" (#406 part b).
    await screen.findByRole('heading', {name: `(${heading})`}, {timeout: FIRST_RENDER_WAIT});
    expect(document.body).toHaveTextContent(`(${body}`);
    expect(document.body).not.toHaveTextContent('(forbidden-invite-heading');
    expect(document.body).not.toHaveTextContent('(forbidden-invite-body');
  },
);

test('an account nobody has checked yet is sent to the entry page, where the check runs', async () => {
  serveVoucherRefusal({
    gatingType: 'wiki_based', viewer: 'refused', certainty: 'temporary',
    reason: 'access-not-checked-yet',
  });
  renderWorkspace('qqx');

  // Catches the dead end of #406 part b: "try again in a few minutes" on a read that never
  // runs the check, with no way to the page that does.
  await screen.findByRole('heading', {name: '(forbidden-unconfirmed-heading)'}, {timeout: FIRST_RENDER_WAIT});
  expect(document.body).toHaveTextContent('(forbidden-unchecked-body');
  expect(document.body).not.toHaveTextContent('(forbidden-unconfirmed-temporary');
  expect(screen.getByRole('link', {name: '(forbidden-unchecked-link)'}))
    .toHaveAttribute('href', '/accept/community-strategy');
});

test('when no check can run the refusal says so, with no entry link and no "try again"', async () => {
  serveVoucherRefusal({
    gatingType: 'wiki_based', viewer: 'refused', certainty: 'temporary',
    reason: 'access-check-not-running',
  });
  renderWorkspace('qqx');

  // S2: a closed consultation (or one with no checker) has no page where the check runs.
  await screen.findByRole('heading', {name: '(forbidden-unconfirmed-heading)'}, {timeout: FIRST_RENDER_WAIT});
  expect(document.body).toHaveTextContent('(forbidden-elig-no-check');
  expect(document.body).not.toHaveTextContent('(forbidden-unchecked-body');
  expect(document.body).not.toHaveTextContent('(forbidden-unconfirmed-temporary');
  expect(screen.queryByRole('link', {name: '(forbidden-unchecked-link)'})).toBeNull();
  expect(screen.queryByRole('button', {name: '(forbidden-elig-try-again)'})).toBeNull();
});

test('a wiki-based refusal the check could not confirm has no entry link', async () => {
  serveVoucherRefusal({
    gatingType: 'wiki_based', viewer: 'refused', certainty: 'temporary', reason: 'access-could-not-confirm',
  });
  renderWorkspace('qqx');

  await screen.findByRole('heading', {name: '(forbidden-unconfirmed-heading)'}, {timeout: FIRST_RENDER_WAIT});
  expect(screen.queryByRole('link', {name: '(forbidden-unchecked-link)'})).toBeNull();
  expect(screen.queryByRole('link', {name: '(forbidden-elig-see-why)'})).toBeNull();
});

test.each([
  ['refused', 'forbidden-access-heading'],
  ['access_lost', 'forbidden-lost-heading'],
] as const)('an account the check refused (%s) is given the way to the rules it does not meet (S8)', async (viewer, heading) => {
  serveVoucherRefusal({
    gatingType: 'wiki_based', viewer, certainty: 'known', reason: 'access-wiki-ineligible',
  });
  renderWorkspace('qqx');

  await screen.findByRole('heading', {name: `(${heading})`}, {timeout: FIRST_RENDER_WAIT});
  expect(screen.getByRole('link', {name: '(forbidden-elig-see-why)'}))
    .toHaveAttribute('href', '/accept/community-strategy');
  expect(screen.queryByRole('link', {name: '(forbidden-unchecked-link)'})).toBeNull();
});

test('the cleanup pause has its own line, not the not-started one (#343)', async () => {
  serve({...workspace, scheduledTransition: null, tabs: [], defaultTab: null, cleanup: true});
  renderWorkspace();

  expect(await screen.findByText(testMessages['conv-cleanup']!, {}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-nothing-available']!)).toBeNull();
});

test('an open consultation with no tab and no cleanup keeps the not-started line', async () => {
  serve({...workspace, scheduledTransition: null, tabs: [], defaultTab: null, cleanup: false});
  renderWorkspace();

  expect(await screen.findByText(testMessages['conv-nothing-available']!, {}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-cleanup']!)).toBeNull();
});

test('a conversation with no statements does not read as all done (#454)', async () => {
  serve(workspace, {
    ...explore,
    currentStatement: null,
    progress: {completed: 0, total: 0, remaining: 0, allDone: true},
  } as Explore);
  renderWorkspace();

  expect(await screen.findByText(testMessages['conv-nostatements-label']!, {}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-alldone-label']!)).toBeNull();
});

test('a participant who has answered every statement still reads as all done', async () => {
  serve(workspace, {
    ...explore,
    currentStatement: null,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
  } as Explore);
  renderWorkspace();

  expect(await screen.findByText(testMessages['conv-alldone-label']!, {}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-nostatements-label']!)).toBeNull();
});

test('a meta statement is labelled, asks about the participant, and offers no rewording', async () => {
  serve(workspace, {
    ...explore,
    currentStatement: {id: 1, text: 'I would stand as a candidate.', isMeta: true, isSeed: true},
    capabilities: {...explore.capabilities, suggestWording: false},
  } as Explore);
  renderWorkspace();

  expect(await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(document.querySelector('.stmt-meta-label')?.textContent).toBe(testMessages['meta-statement-label']);
  expect(screen.getByText(testMessages['conv-vote-meta-prompt']!)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  await screen.findByRole('button', {name: /Next statement/});
  expect(document.querySelector('#triad-suggest')).toBeNull();
});

test('an ordinary statement keeps its label and the rewording option', async () => {
  serve(workspace);
  renderWorkspace();

  expect(await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(document.querySelector('.stmt-meta-label')?.textContent).toBe(testMessages['conv-vote-statement-label']);
  expect(screen.queryByText(testMessages['conv-vote-meta-prompt']!)).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  await screen.findByRole('button', {name: /Next statement/});
  expect(document.querySelector('#triad-suggest')).not.toBeNull();
});

/** New statements closed by hand (#304 part a). */
test('closed new statements leave a reason in the Propose place, and no button', async () => {
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: false, closed: true, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    capabilities: {...explore.capabilities, submitNewStatement: false},
  });
  renderWorkspace('qqx');

  // The reason is text in the button's place, not a button that does nothing (BB-2).
  const locked = await screen.findByText('(conv-newstmt-closed)', {}, {timeout: FIRST_RENDER_WAIT});
  expect(locked.closest('#triad-newstmt-locked')).not.toBeNull();
  expect(screen.queryByRole('button', {name: '(conv-triad-newstmt-title)'})).toBeNull();
});

test('closed new statements still let a participant suggest a rewording', async () => {
  serve(workspace, {
    ...explore,
    newStatement: {unlocked: false, closed: true, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    capabilities: {...explore.capabilities, submitNewStatement: false},
  });
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT}));

  expect(await screen.findByRole('button', {name: '(conv-triad-suggest-title)'})).toBeInTheDocument();
  expect(screen.getByText('(conv-newstmt-closed)').closest('#triad-newstmt-locked')).not.toBeNull();
});

test('a statement refused because new statements just closed keeps the typed text', async () => {
  await submitFailingStatement('new_statements_closed', 409);

  expect(await screen.findByText('(conv-err-new-statements-closed)')).toHaveAttribute('role', 'alert');
  expect(document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!.value).toBe('A new angle.');
});

test('after that refusal the New statement card locks without a reload', async () => {
  await submitFailingStatement('new_statements_closed', 409);
  // What the server now says; served only after the refusal.
  server.use(http.get(EXPLORE_URL, () => HttpResponse.json({data: {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: false, closed: true, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    capabilities: {...explore.capabilities, submitNewStatement: false},
  }})));
  await screen.findByText('(conv-err-new-statements-closed)');

  fireEvent.click(screen.getByRole('button', {name: '(common-cancel)'}));
  await waitFor(() => expect(screen.getByText('(conv-newstmt-closed)').closest('#triad-newstmt-locked'))
    .not.toBeNull(), {timeout: 10_000});
});

/** Two-step submit (#559 part a, owner B9-2/B9-3, 2026-12-15): Submit runs the checks; with
 *  nothing noticed the statement goes straight in, otherwise the step lists what was noticed,
 *  its Submit is always there, and nothing is sent until it is pressed. */
const CHECK_URL = new URL('/api/v1/conversations/community-strategy/statement-checks/:criterion', globalThis.location.origin).toString();

async function openCheckStep(answers: Record<string, {noticed: boolean; suggestion?: string | null; existing?: {text: string} | null} | 'fail'>, text = 'Label: meetings should be shorter') {
  const posted: string[] = [];
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    statementChecks: Object.keys(answers) as Explore['statementChecks'],
  });
  server.use(
    http.post(CHECK_URL, ({params}) => {
      const answer = answers[params.criterion as string]!;
      if (answer === 'fail') return HttpResponse.json({error: {code: 'upstream_unavailable', message: 'x'}}, {status: 502});
      return HttpResponse.json({data: {criterion: params.criterion, noticed: answer.noticed, suggestion: answer.suggestion ?? null, existing: answer.existing ?? null}});
    }),
    http.post(STATEMENTS_URL, async ({request}) => {
      posted.push(((await request.json()) as {text: string}).text);
      return HttpResponse.json({error: {code: 'upstream_unavailable', message: 'x'}}, {status: 502});
    }),
  );
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  const field = document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!;
  fireEvent.change(field, {target: {value: text}});
  await screen.findByRole('switch', {name: '(conv-check-preference)', checked: true});
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));
  // The findings: one line each above the buttons, no heading (#711).
  const heading = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('.statement-check-findings');
    if (!found) throw new Error('no findings yet');
    return found;
  });
  return {field, heading, posted};
}

test('Check lists what was noticed as text, moves focus to the step and sends nothing yet', async () => {
  const {field, heading, posted} = await openCheckStep({question: {noticed: false}, neutral: {noticed: true}, label: 'fail'});

  // The findings must have focus as soon as the controls are available.
  expect(heading).toHaveFocus();
  // What takes the focus has a name, so a screen reader reads the findings.
  expect(heading).toHaveAccessibleName();
  const items = [...heading.querySelectorAll('.statement-check-finding')];
  // Catches a failed check being mentioned, and a quiet one listed as a problem; the last
  // line ends with "Writing tips", which opens the tips pop-up (#711).
  expect(items.map((item) => item.firstChild?.textContent)).toEqual(['(conv-check-neutral)']);
  expect(within(items[0] as HTMLElement).getByRole('button', {name: '(conv-writing-tips)'})).toBeInTheDocument();
  expect(screen.queryByRole('heading', {name: /conv-check/})).toBeNull();
  expect(field).toHaveValue('Label: meetings should be shorter');
  expect(posted).toEqual([]);
  expect(screen.getByRole('button', {name: '(conv-check-edit)'})).toBeEnabled();
  expect(screen.getByRole('button', {name: '(conv-composer-submit)'})).toBeEnabled();
});

test('privacy and phrasing are optional tips and never silently change a submission', async () => {
  const draft = 'I think @editor should join.';
  const {heading, posted} = await openCheckStep({
    contact: {noticed: true, suggestion: 'I think should join.'}, framing: {noticed: true},
  }, draft);
  expect(heading).toHaveTextContent('(conv-check-contact)');
  expect(heading).toHaveTextContent('(conv-check-framing)');
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit)'}));
  await waitFor(() => expect(posted).toEqual([draft]));
});

test('topic advice leaves the original intact until the author chooses the edited text', async () => {
  const draft = 'Dr Lane, please consider longer opening hours.';
  const {field, heading, posted} = await openCheckStep({
    topic: {noticed: true, suggestion: 'please consider longer opening hours.'},
  }, draft);
  expect(heading).toHaveAccessibleName('(conv-check-topic)');
  expect(field).toHaveValue(draft);
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-edit-suggestion)'}));
  const replacement = 'The library should stay open later.';
  fireEvent.change(screen.getByLabelText('(conv-check-edit-suggestion)'), {target: {value: replacement}});
  expect(field).toHaveValue(draft);
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-use)'}));
  expect(field).toHaveValue(replacement);
  expect(field).toHaveFocus();
  expect(posted).toEqual([]);
});

test.each(['saved', 'switch', 'unavailable'])('skips all optional requests with checks off or unknown (%s)', async (mode) => {
  const requests: string[] = [];
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    statementChecks: ['question', 'framing', 'contact', 'topic', 'similar'],
  });
  const preferences = (choice: boolean) => HttpResponse.json({data: {
    writingTips: {default: true, choice: null}, statementChecks: {default: true, choice},
  }});
  server.use(
    http.get(PREFERENCES_URL, () => mode === 'unavailable'
      ? new HttpResponse(null, {status: 503}) : preferences(mode === 'switch')),
    http.put(PREFERENCES_URL, async ({request}) => {
      expect(await request.json()).toEqual({feature: 'statementChecks', enabled: false});
      return preferences(false);
    }),
    http.post(CHECK_URL, () => {
      requests.push('checked');
      return new HttpResponse(null, {status: 500});
    }),
    http.post(STATEMENTS_URL, async ({request}) => {
      requests.push(((await request.json()) as {text: string}).text);
      return HttpResponse.json({error: {code: 'upstream_unavailable', message: 'x'}}, {status: 502});
    }),
  );
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  const field = screen.getByRole('textbox', {name: '(conv-triad-newstmt-title)'});
  fireEvent.change(field, {target: {value: 'Keep my work'}});
  if (mode !== 'unavailable') {
    const toggle = await screen.findByRole('switch', {name: '(conv-check-preference)'});
    if (mode === 'switch') fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(screen.getByRole('switch', {name: '(conv-writing-tips)'})).toBeChecked();
  }
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));
  await waitFor(() => expect(requests).toEqual(['Keep my work']));
});

test('with nothing noticed, Submit sends the text as typed, without a step', async () => {
  const posted: string[] = [];
  serve(workspace, {
    ...explore,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true},
    newStatement: {unlocked: true, closed: false, unlockAfter: 4, quota: 3, used: 0, remaining: 3},
    statementChecks: ['question', 'label'],
  });
  server.use(
    http.post(CHECK_URL, ({params}) => HttpResponse.json({data: {criterion: params.criterion, noticed: false, suggestion: null}})),
    http.post(STATEMENTS_URL, async ({request}) => {
      posted.push(((await request.json()) as {text: string}).text);
      return HttpResponse.json({error: {code: 'upstream_unavailable', message: 'x'}}, {status: 502});
    }),
  );
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT}));
  fireEvent.change(document.querySelector('.v2-composer-textarea')!, {target: {value: 'Meetings should be shorter'}});
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));

  await screen.findByRole('alert');
  expect(posted).toEqual(['Meetings should be shorter']);
  expect(document.querySelector('.statement-check-findings')).toBeNull();
});

test('"Use this text" puts the suggestion in the box and returns to editing', async () => {
  const {field} = await openCheckStep({label: {noticed: true, suggestion: 'Meetings should be shorter'}});

  expect(screen.getByText('Meetings should be shorter')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-use)'}));

  expect(field).toHaveValue('Meetings should be shorter');
  await waitFor(() => expect(field).toHaveFocus());
  expect(document.querySelector('.statement-check-findings')).toBeNull();
  expect(screen.getByRole('button', {name: '(conv-composer-submit-first)'})).toBeEnabled();
});

test('"Keep editing" keeps the text and gives the box back', async () => {
  const {field} = await openCheckStep({neutral: {noticed: true}});

  expect(field).toHaveAttribute('readonly');
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-edit)'}));

  expect(field).not.toHaveAttribute('readonly');
  expect(field).toHaveValue('Label: meetings should be shorter');
  await waitFor(() => expect(field).toHaveFocus());
});

const PREFERENCES_URL = new URL('/api/v1/feature-preferences', globalThis.location.origin).toString();

test('published report help leaves the final report accessible even with the card turned off', async () => {
  serve({...closedWorkspace, links: {...closedWorkspace.links, results: '/report'}});
  server.use(http.put(PREFERENCES_URL, () => HttpResponse.json({data: {reportTip: {default: true, choice: false}}})));
  renderWorkspace('qqx');
  const toggle = await screen.findByRole('switch', {name: '(conv-tip-name: (conv-read-report))'}, {timeout: FIRST_RENDER_WAIT});
  expect(screen.getByText('(conv-tip-report)')).toBeVisible();
  expect(screen.getByRole('link', {name: /conv-tip-guide/})).toHaveAttribute('href', '/help/reports');
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(screen.queryByText('(conv-tip-report)')).toBeNull();
  expect(screen.getByRole('link', {name: '(conv-read-report)'})).toHaveAttribute('href', '/c/community-strategy/report');
});

test.each([
  {practiceConsent: {messageKey: 'accept-consent'}},
  {accessLost: {gatingType: 'invite_only', reason: 'access-invite-required', requestText: null}},
] as const)('help never reads or offers settings while consent or access is missing (%o)', async (gate) => {
  let reads = 0;
  server.use(http.get(PREFERENCES_URL, () => {
    reads += 1;
    return HttpResponse.json({data: {proposeTip: {default: true, choice: null}}});
  }));
  serve({...workspace, ...gate}, {...explore, statementChecks: ['question'], currentStatement: null,
    progress: {completed: 12, total: 12, remaining: 0, allDone: true}});
  renderWorkspace('qqx');
  expect(await screen.findByRole('button', {name: '(conv-triad-newstmt-title)'}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '(conv-triad-newstmt-title)'}));
  expect(await screen.findByRole('textbox', {name: '(conv-triad-newstmt-title)'})).toBeVisible();
  expect(screen.queryByRole('switch')).toBeNull();
  expect(reads).toBe(0);
});

test.each([
  {practiceConsent: {messageKey: 'accept-consent'}},
  {accessLost: {gatingType: 'invite_only', reason: 'access-invite-required', requestText: null}},
] as const)('no order preference is loaded or offered before consent or after access loss (%o)', async (gate) => {
  let reads = 0;
  server.use(http.get(PREFERENCES_URL, () => {
    reads += 1;
    return HttpResponse.json({data: {groupRewordings: {default: false, choice: null}}});
  }));
  serve({...workspace, ...gate});
  renderWorkspace('qqx');
  await screen.findByRole('button', {name: '(conv-vote-pass)'}, {timeout: FIRST_RENDER_WAIT});
  expect(screen.queryByRole('switch', {name: '(conv-group-rewordings)'})).toBeNull();
  expect(reads).toBe(0);
});

test('grouping rewordings takes effect on Next and lets readers disclose the original', async () => {
  serve(workspace);
  const writes: unknown[] = [];
  server.use(http.put(PREFERENCES_URL, async ({request}) => {
    writes.push(await request.json());
    return HttpResponse.json({data: {
      writingTips: {default: true, choice: null},
      groupRewordings: {default: false, choice: true},
    }});
  }));
  renderWorkspace();
  const toggle = await screen.findByRole('switch', {name: 'Show rewordings together', checked: false},
    {timeout: FIRST_RENDER_WAIT});
  const original = explore.currentStatement!.text;
  const next = {id: 14, text: 'Invest in shared tooling.', originalStatement: original, isMeta: false, isSeed: false};
  server.use(http.get(EXPLORE_URL, () => HttpResponse.json({data: {...explore, currentStatement: next}})));
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).toBeChecked());
  expect(writes).toEqual([{feature: 'groupRewordings', enabled: true}]);
  expect(screen.getByText(original, {selector: '#statement-text'})).toBeVisible();
  expect(screen.queryByText(next.text)).toBeNull();

  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  fireEvent.click(await screen.findByRole('button', {name: /Next statement/}));
  await waitFor(() => expect(document.getElementById('statement-text')).toHaveTextContent(next.text));
  const note = 'Rewording of an earlier statement';
  expect(document.getElementById('statement-live')).toHaveTextContent(note);
  expect(screen.getByText(original)).not.toBeVisible();
  fireEvent.click(screen.getByText(note, {selector: 'summary'}));
  expect(screen.getByText(original)).toBeVisible();
});

test('the writing tips switch keeps the draft and checks intact and sends only the chosen setting', async () => {
  const calls: unknown[] = [];
  server.use(http.put(PREFERENCES_URL, async ({request}) => {
    const body = await request.json() as {enabled: boolean};
    calls.push({body, token: request.headers.get('X-CSRFToken')});
    return HttpResponse.json({data: {groupRewordings: {default: false, choice: null}, writingTips: {default: true, choice: body.enabled}}});
  }));
  const {field, heading, posted} = await openCheckStep({neutral: {noticed: true}});
  const toggle = await screen.findByRole('switch', {name: '(conv-writing-tips)', checked: true});
  expect(toggle).toHaveTextContent('(conv-feature-on: (conv-writing-tips))');
  expect(screen.getAllByRole('button', {name: '(conv-writing-tips)'})).toHaveLength(2);
  toggle.focus();
  fireEvent.click(toggle);

  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(toggle).toHaveFocus();
  expect(toggle).toHaveTextContent('(conv-feature-off: (conv-writing-tips))');
  expect(screen.queryByRole('button', {name: '(conv-writing-tips)'})).toBeNull();
  expect(field).toHaveValue('Label: meetings should be shorter');
  expect(heading).toHaveTextContent('(conv-check-neutral)');
  expect(screen.getByRole('button', {name: '(conv-composer-submit)'})).toBeEnabled();

  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).toBeChecked());
  expect(screen.getAllByRole('button', {name: '(conv-writing-tips)'})).toHaveLength(2);
  expect(calls).toEqual([false, true].map((enabled) => ({
    body: {feature: 'writingTips', enabled}, token: 'test-csrf-token',
  })));
  expect(posted).toEqual([]);
});

test('the rewording box respects a stored opt-out and a failed save leaves the switch off', async () => {
  serve(workspace);
  server.use(
    http.get(PREFERENCES_URL, () => HttpResponse.json({data: {groupRewordings: {default: false, choice: null}, writingTips: {default: true, choice: false}}})),
    http.put(PREFERENCES_URL, () => HttpResponse.json({error: {code: 'rate_limited', message: 'x'}}, {status: 429})),
  );
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-pass)'}, {timeout: FIRST_RENDER_WAIT}));
  expect(screen.queryByRole('switch', {name: '(conv-writing-tips)'})).toBeNull();
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-suggest-title)'}));
  const toggle = await screen.findByRole('switch', {name: '(conv-writing-tips)', checked: false});
  const field = screen.getByRole('textbox', {name: '(conv-triad-suggest-title)'});
  fireEvent.change(field, {target: {value: 'Keep my work'}});
  fireEvent.click(toggle);

  expect(await screen.findByText('(conv-feature-save-failed)')).toHaveAttribute('role', 'alert');
  expect(toggle).not.toBeChecked();
  expect(screen.queryByRole('button', {name: '(conv-writing-tips)'})).toBeNull();
  expect(field).toHaveValue('Keep my work');
  expect(screen.getByRole('button', {name: '(conv-composer-submit-first)'})).toBeEnabled();
});

/** A rewording far from its original (#469, owner B9-4): a question, not a refusal. */
async function openFarRewordingQuestion(remaining = 3, unlocked = true) {
  const posted: {body: Record<string, unknown>; key: string | null}[] = [];
  serve(workspace, {
    ...explore,
    newStatement: {unlocked, closed: false, unlockAfter: 4, quota: 3, used: 3 - remaining, remaining},
  });
  server.use(http.post(STATEMENTS_URL, async ({request}) => {
    const body = (await request.json()) as Record<string, unknown>;
    posted.push({body, key: request.headers.get('Idempotency-Key')});
    if (body.derivedFromStatementId === 12 && body.confirmedRewording !== true) {
      return HttpResponse.json({error: {code: 'derivative_similarity_too_low', message: SERVER_ENGLISH}}, {status: 409});
    }
    return HttpResponse.json({error: {code: 'upstream_unavailable', message: SERVER_ENGLISH}}, {status: 502});
  }));
  renderWorkspace('qqx');
  // The rewording option opens after a response, as on the page.
  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-pass)'}, {timeout: FIRST_RENDER_WAIT}));
  fireEvent.click(await screen.findByRole('button', {name: '(conv-triad-suggest-title)'}));
  const field = document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')!;
  // The original wording starts out selected, ready to be typed over.
  expect([field.selectionStart, field.selectionEnd]).toEqual([0, field.value.length]);
  fireEvent.change(field, {target: {value: 'Something else entirely.'}});
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit-first)'}));
  const heading = await screen.findByRole('heading', {name: '(conv-far-rewording-heading)'});
  return {field, heading, posted};
}

test('a far rewording is asked about, with the text kept and nothing marked as an error', async () => {
  const {field, heading} = await openFarRewordingQuestion();

  expect(heading).toHaveFocus();
  expect(field).toHaveValue('Something else entirely.');
  expect(field).not.toHaveAttribute('aria-invalid');
  // Catches the box and the main Submit coming back while the question waits for an answer.
  expect(field).toHaveAttribute('readonly');
  expect(screen.queryByRole('button', {name: '(conv-composer-submit-first)'})).toBeNull();
  // The page's own live-consultation warning is an alert too; none comes from the composer.
  expect(document.querySelector('.v2-composer [role="alert"]')).toBeNull();
  expect(document.body).not.toHaveTextContent(SERVER_ENGLISH);
});

test('confirming resends the same text as a rewording, with the flag and the same key', async () => {
  const {posted} = await openFarRewordingQuestion();

  fireEvent.click(screen.getByRole('button', {name: '(conv-far-rewording-confirm)'}));
  await screen.findByRole('alert');

  expect(posted).toHaveLength(2);
  expect(posted[1]!.body).toEqual({text: 'Something else entirely.', derivedFromStatementId: 12, confirmedRewording: true});
  expect(posted[1]!.key).toBe(posted[0]!.key);
});

test('"Submit as a new statement instead" sends it unlinked, and only while a slot is free', async () => {
  const {posted} = await openFarRewordingQuestion();

  fireEvent.click(screen.getByRole('button', {name: '(conv-far-rewording-as-new)'}));
  await screen.findByRole('alert');
  expect(posted[1]!.body).toEqual({text: 'Something else entirely.'});
  // Its own key: the rewording attempt and the new statement are different requests.
  expect(posted[1]!.key).toBe(`${posted[0]!.key}-new`);
});

test('the response that unlocks new statements also unlocks "as a new statement"', async () => {
  // Three responses, unlocked after four: the Pass in the helper is the fourth. The page
  // still holds the server's "not unlocked"; the New statement card counts the response.
  await openFarRewordingQuestion(3, false);

  expect(screen.getByRole('button', {name: '(conv-far-rewording-as-new)'})).toBeEnabled();
});

test('with no slot left there is no "as a new statement" choice', async () => {
  await openFarRewordingQuestion(0);

  expect(screen.queryByRole('button', {name: '(conv-far-rewording-as-new)'})).toBeNull();
  expect(screen.getByRole('button', {name: '(conv-far-rewording-confirm)'})).toBeEnabled();
});

test('"Keep editing" returns to the box with the text intact', async () => {
  const {field} = await openFarRewordingQuestion();

  fireEvent.click(screen.getByRole('button', {name: '(conv-check-edit)'}));

  // The question closes on the mutation's reset, which renders a tick later.
  await waitFor(() => expect(screen.queryByRole('heading', {name: '(conv-far-rewording-heading)'})).toBeNull());
  expect(field).toHaveFocus();
  expect(field).toHaveValue('Something else entirely.');
  // Nothing selected: the next key adds to the rewording instead of replacing it.
  expect(field.selectionStart).toBe(field.selectionEnd);
  expect(field).not.toHaveAttribute('readonly');
});

test('a similar statement is quoted as someone else\'s (#561)', async () => {
  await openCheckStep({similar: {noticed: true, existing: {text: 'Meetings should be short.'}}});

  const item = document.querySelector<HTMLElement>('.statement-check-finding')!;
  expect(item).toHaveTextContent('(conv-check-similar)');
  // Catches the other statement's text being shown as if it were the participant's draft.
  expect(within(item).getByText('Meetings should be short.').closest('blockquote')).not.toBeNull();
  expect(document.querySelector<HTMLTextAreaElement>('.v2-composer-textarea')).toHaveValue('Label: meetings should be shorter');
});

const previousAnswers: Explore['answers'] = [
  {statement: {id: 0, text: 'Support local festivals.', isMeta: false, isSeed: true}, choice: 'pass', voted: true},
  {statement: {id: 7, text: 'Publish an annual newsletter.', isMeta: false, isSeed: false}, choice: 'agree', voted: true},
  {statement: {id: 8, text: 'Invite new editors.', isMeta: false, isSeed: false}, choice: null, voted: false},
];

test('the completed Explore deck shows a private review and changes just the selected response', async () => {
  const saved: unknown[] = [];
  serve(workspace, {...explore, answers: previousAnswers, currentStatement: null,
    progress: {completed: 3, total: 3, remaining: 0, allDone: true}});
  server.use(http.put(VOTE_URL, async ({params, request}) => {
    const body = await request.json() as {choice: string};
    saved.push([params.statementId, body, Boolean(request.headers.get('X-CSRFToken'))]);
    return HttpResponse.json({data: {statementId: Number(params.statementId), choice: body.choice}});
  }));
  renderWorkspace();
  const first = await screen.findByText('Support local festivals.', {}, {timeout: FIRST_RENDER_WAIT});
  const row = within(first.closest('li')!);
  expect(row.getByText('Your response: Pass')).toBeVisible();
  expect(screen.getByText('You proposed this statement.')).toBeVisible();
  expect(screen.getAllByRole('button', {name: 'change'})).toHaveLength(2);
  fireEvent.click(row.getByRole('button', {name: 'change'}));
  expect(row.getByRole('button', {name: 'Pass', pressed: true})).toBeVisible();
  fireEvent.click(row.getByRole('button', {name: 'Disagree'}));
  expect(await row.findByText('Your response: Disagree')).toBeVisible();
  expect(saved).toEqual([['0', {choice: 'disagree'}, true]]);
  expect(screen.getByText('Your response: Agree')).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '3');
  await waitFor(() => expect(row.getByRole('button', {name: 'change'})).toHaveFocus());
});

test('the mid-deck review opens on demand, leaving the active card and failed edits intact', async () => {
  const requests: string[] = [];
  serve(workspace);
  server.use(
    http.get(EXPLORE_URL, ({request}) => {
      const query = new URL(request.url).search;
      requests.push(query);
      return HttpResponse.json({data: query ? {...explore, answers: previousAnswers} : explore});
    }),
    http.put(VOTE_URL, () => HttpResponse.json({error: {code: 'upstream_unavailable'}}, {status: 502})),
  );
  renderWorkspace();
  const summary = await screen.findByText('Your responses', {}, {timeout: FIRST_RENDER_WAIT});
  expect(requests).toEqual(['']);
  fireEvent.click(summary);
  const first = await screen.findByText('Support local festivals.');
  expect(requests).toEqual(['', '?includeAnswers=true']);
  const row = within(first.closest('li')!);
  fireEvent.click(row.getByRole('button', {name: 'change'}));
  fireEvent.click(row.getByRole('button', {name: 'Agree'}));
  expect(await row.findByRole('alert')).toBeVisible();
  expect(row.getByText('Your response: Pass')).toBeVisible();
  fireEvent.click(row.getByRole('button', {name: 'Cancel'}));
  expect(row.queryByRole('alert')).toBeNull();
  expect(screen.getByText(explore.currentStatement!.text, {selector: '#statement-text'})).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '3');
});

test('a failed change to an earlier answer is reported after the list is closed, and Next waits for it', async () => {
  serve(workspace);
  let answer = () => {};
  const answered = new Promise<void>((resolve) => { answer = resolve; });
  server.use(
    http.get(EXPLORE_URL, ({request}) => HttpResponse.json({
      data: new URL(request.url).search ? {...explore, answers: previousAnswers} : explore,
    })),
    http.put(VOTE_URL.replace(':statementId', '7'), async () => {
      await answered;
      return HttpResponse.json({error: {code: 'upstream_unavailable'}}, {status: 502});
    }),
  );
  renderWorkspace('qqx');
  fireEvent.click(await screen.findByRole('button', {name: '(conv-vote-agree)'}, {timeout: FIRST_RENDER_WAIT}));
  const next = await screen.findByRole('button', {name: '(conv-triad-next-title)'});
  const summary = screen.getByText('(conv-review-heading)');
  const list = summary.closest('details')!;
  fireEvent.click(summary);
  const row = within((await screen.findByText('Publish an annual newsletter.')).closest('li')!);
  fireEvent.click(row.getByRole('button', {name: '(conv-vote-change)'}));
  fireEvent.click(row.getByRole('button', {name: '(conv-vote-disagree)'}));
  await waitFor(() => expect(next).toHaveAttribute('aria-disabled', 'true'));
  fireEvent.click(summary);
  await waitFor(() => expect(list.querySelector('ul')).toBeNull());

  answer();
  const alert = await screen.findByText('(conv-err-submit-vote)');
  expect(alert).toHaveAttribute('role', 'alert');
  expect(list).not.toContainElement(alert);
  expect(next).toHaveAttribute('aria-disabled', 'false');
  // Opened again, the list reports it once, next to the answer it is about.
  fireEvent.click(summary);
  await waitFor(() => expect(list).toContainElement(screen.getByText('(conv-err-submit-vote)')));
});

const PACK_URL = EXPLORE_URL + '/packs';

function serveCheckpoint(size: number, next: number, client = createQueryClient()) {
  const submitted: unknown[] = [];
  let votes = 0;
  serve(workspace);
  server.use(
    http.get(EXPLORE_URL, () => HttpResponse.json({data: {
      ...explore,
      currentStatement: votes ? (next ? {...explore.currentStatement, text: 'Next pack', id: 27} : null) : explore.currentStatement,
      progress: {completed: size - (votes ? 0 : 1), total: size + next, remaining: next + (votes ? 0 : 1), allDone: !!votes && !next},
    }})),
    http.put(VOTE_URL, async ({request}) => HttpResponse.json({data: {
      statementId: 12, choice: ((await request.json()) as {choice: string}).choice,
      pack: votes++ ? undefined : {number: 1, size, next, reviewable: true}, passReason: null, links: {explore: EXPLORE_URL},
    }})),
    http.post(PACK_URL, async ({request}) => {
      submitted.push(await request.json());
      return HttpResponse.json({data: {answers: Array.from({length: size}, (_, index) => ({
        text: 'Response ' + index, choice: 'agree',
      }))}});
    }),
  );
  renderWorkspace('en', client);
  return submitted;
}

test('the tenth answer offers private review in a read-only table and a way to continue', async () => {
  const submitted = serveCheckpoint(10, 10);
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));
  const banner = await screen.findByRole('heading', {name: "Pack 1 complete: 10 responses"});
  await waitFor(() => expect(banner).toHaveFocus());
  expect(screen.getByRole('button', {name: /Next 10/})).toBeEnabled();
  expect(submitted).toEqual([]);
  fireEvent.click(screen.getByRole('button', {name: 'Review these responses'}));
  const table = await screen.findByRole('table', {name: 'Pack 1'});
  expect(submitted).toEqual([{number: 1, compare: false}]);
  expect(within(table).getAllByRole('columnheader')).toHaveLength(2);
  expect(within(table).getAllByRole('rowheader')).toHaveLength(10);
  expect(within(table).getAllByText('Agree')).toHaveLength(10);
  expect(screen.queryByRole('button', {name: /Agree|Disagree|change/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Next 10'}));
  expect(await screen.findByText('Next pack', {selector: ':not(.sr-only)'})).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
});

test('a connection that comes back leaves the finished pack on screen', async () => {
  serveCheckpoint(10, 10);
  let reads = 0;
  server.events.on('request:start', ({request}) => { if (request.url === EXPLORE_URL) reads += 1; });
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));
  const banner = await screen.findByRole('heading', {name: /complete: 10 responses/});
  const before = reads;
  // A suspense query counts as fresh for its first second, and a fresh one is never read again.
  const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000);
  try {
    act(() => onlineManager.setOnline(false));
    act(() => onlineManager.setOnline(true));
    // Long enough for a read that should not happen to start and land.
    await act(() => new Promise((resolve) => { setTimeout(resolve, 200); }));
  } finally {
    clock.mockRestore();
    onlineManager.setOnline(true);
    server.events.removeAllListeners();
  }
  expect(reads).toBe(before);
  expect(banner).toBeVisible();
});

test('a finished pack is not shown again on a card that arrived without Next statement', async () => {
  const client = createQueryClient();
  serveCheckpoint(10, 10, client);
  server.use(http.put(VOTE_URL.replace(':statementId', '27'), () => HttpResponse.json({data: {
    statementId: 27, choice: 'agree', passReason: null, links: {explore: EXPLORE_URL},
  }})));
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));
  await screen.findByRole('heading', {name: /complete: 10 responses/});
  await act(() => client.invalidateQueries({queryKey: exploreStateQuery('community-strategy').queryKey}));
  await screen.findByText('Next pack', {selector: ':not(.sr-only)'});
  // Past the guard that ignores a click on a card that has only just appeared (#505).
  const clock = vi.spyOn(performance, 'now').mockReturnValue(performance.now() + VOTE_KEY_GUARD_MS);
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));
  clock.mockRestore();
  expect(await screen.findByRole('button', {name: 'change'})).toBeVisible();
  expect(screen.queryByRole('heading', {name: /complete: 10 responses/})).toBeNull();
});

test('a short last pack can be corrected and finished without opening a review', async () => {
  const submitted = serveCheckpoint(3, 0);
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));
  await screen.findByRole('heading', {name: /complete: 3 responses/});
  fireEvent.click(screen.getByRole('button', {name: 'change'}));
  fireEvent.click(screen.getByRole('button', {name: 'Disagree'}));
  fireEvent.click(await screen.findByRole('button', {name: 'Finish'}));
  expect(await screen.findByText(testMessages['conv-alldone-label']!)).toBeVisible();
  expect(submitted).toEqual([]);
});

/** The stop after a pack in a consultation with results during Explore (Settings > Beta). */
function servePause({next = 10, locked = false} = {}) {
  const opened: unknown[] = [];
  const voted: unknown[] = [];
  let fixed = locked;
  const answer = {statement: {id: 3, text: 'Response 0', isMeta: false, isSeed: false}, voted: true, choice: 'agree'};
  serve(workspace);
  server.use(
    http.get(EXPLORE_URL, ({request}) => HttpResponse.json({data: {
      ...explore, pack: {number: 1, size: 10, next, locked: fixed},
      currentStatement: next ? {...explore.currentStatement, text: 'Next card'} : null,
      progress: {completed: 10, total: 10 + next, remaining: next, allDone: !next},
      ...(request.url.includes('includeAnswers') ? {answers: [{...answer, ...(fixed ? {locked: true} : {})}]} : {}),
    }})),
    http.put(VOTE_URL, async ({request}) => { voted.push(await request.json()); return HttpResponse.error(); }),
    http.post(PACK_URL, async ({request}) => {
      opened.push(await request.json());
      if (opened.length === 1) return HttpResponse.json({error: {code: 'service_unavailable', message: 'x'}}, {status: 503});
      fixed = true;
      const counts = {agree: null, pass: null, disagree: null, voters: {lower: 10, upper: 14}};
      const band = (lower: number) => ({lower, upper: lower + 10});
      return HttpResponse.json({data: {floor: 10, answers: [
        {text: 'Response 0', choice: 'agree', tally: {belowFloor: true, percentages: null, counts: null}},
        {text: 'Response 1', choice: 'pass', tally: {belowFloor: false, counts,
          percentages: {agree: band(60), pass: band(20), disagree: band(10)}}},
      ]}});
    }),
  );
  renderWorkspace();
  return {opened, voted};
}

test('the stop after a pack says what opening the results does, shows them, and goes on', async () => {
  const {opened, voted} = servePause();
  const heading = await screen.findByRole('heading', {name: /Pack 1/}, {timeout: FIRST_RENDER_WAIT});
  await waitFor(() => expect(heading).toHaveFocus());
  expect(screen.queryByText('Next card')).toBeNull();
  expect(screen.queryByRole('button', {name: 'Agree'})).toBeNull();
  const look = screen.getByRole('button', {name: testMessages['conv-pack-results']!});
  expect(look).toHaveAccessibleDescription(testMessages['conv-pack-locks']);
  // An earlier answer can still change here.
  fireEvent.click(screen.getByText(testMessages['conv-review-heading']!));
  expect(await screen.findByRole('button', {name: 'change'})).toBeVisible();

  fireEvent.click(look);
  expect((await screen.findByText(testMessages['conv-pack-unavailable']!)).closest('[role=alert]')).not.toBeNull();
  expect(screen.getByText(testMessages['conv-pack-locks']!)).toBeVisible();
  fireEvent.click(look);
  const table = await screen.findByRole('table', {name: 'Pack 1'});
  await waitFor(() => expect(table.querySelector('caption')).toHaveFocus());
  expect(opened).toEqual(Array(2).fill({number: 1, compare: true}));
  expect(within(table).getAllByRole('columnheader')).toHaveLength(3);
  expect(within(table).getAllByRole('rowheader')).toHaveLength(2);
  expect(within(table).getByText(testMessages['conv-pack-few']!)).toBeVisible();
  expect(within(table).queryByRole('button')).toBeNull();
  expect(screen.getByText(testMessages['conv-pack-locked']!)).toBeVisible();
  // The list of earlier answers follows.
  expect(await screen.findByText(testMessages['conv-review-locked']!)).toBeVisible();
  expect(screen.queryByRole('button', {name: 'change'})).toBeNull();

  fireEvent.click(screen.getByRole('button', {name: 'Next 10'}));
  expect(await screen.findByText('Next card', {selector: ':not(.sr-only)'})).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  // The second click of a double click does not answer the card that appears.
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}), {detail: 2});
  // Long enough for a vote that should not be sent to arrive.
  await act(() => new Promise((resolve) => { setTimeout(resolve, 100); }));
  expect(voted).toEqual([]);
});

test('going on without looking opens nothing, also after the last pack', async () => {
  const {opened} = servePause({next: 0});
  fireEvent.click(await screen.findByRole('button', {name: testMessages['conv-pack-finish']!}, {timeout: FIRST_RENDER_WAIT}));
  expect(await screen.findByText(testMessages['conv-alldone-label']!)).toBeVisible();
  expect(opened).toEqual([]);
});

test('results opened on another device: the stop says the answers are fixed', async () => {
  servePause({locked: true});
  expect(await screen.findByText(testMessages['conv-pack-locked']!, {}, {timeout: FIRST_RENDER_WAIT})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-pack-locks']!)).toBeNull();
});

test('a fixed answer changed from an old card is refused, with a way on', async () => {
  let reads = 0;
  serve(workspace);
  server.use(
    http.get(EXPLORE_URL, () => HttpResponse.json({data: reads++ ? {...explore,
      currentStatement: {...explore.currentStatement, id: 27, text: 'Next card'}} : explore})),
    http.put(VOTE_URL, () => HttpResponse.json({error: {code: 'answer_locked', message: 'x'}}, {status: 409})),
  );
  renderWorkspace();
  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}, {timeout: FIRST_RENDER_WAIT}));
  expect(await screen.findByText(testMessages['conv-err-answer-locked']!)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: testMessages['conv-triad-next-title']!}));
  expect(await screen.findByText('Next card', {selector: ':not(.sr-only)'})).toBeVisible();
  expect(screen.queryByText(testMessages['conv-err-answer-locked']!)).toBeNull();
});

test('editing a suggested wording leaves the draft unchanged until use', async () => {
  const draft = 'Check with @editor before changing the page.';
  const {field, posted} = await openCheckStep({
    contact: {noticed: true, suggestion: 'Check before changing the page.'},
  }, draft);
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-edit-suggestion)'}));
  const copy = screen.getByRole('textbox', {name: '(conv-check-edit-suggestion)'});
  expect(copy).toHaveFocus();
  expect(copy).toHaveValue('Check before changing the page.');
  const use = screen.getByRole('button', {name: '(conv-check-use)'});
  fireEvent.change(copy, {target: {value: 'z'.repeat(281)}});
  expect(copy).toHaveValue('z'.repeat(281));
  expect(copy).toHaveAttribute('aria-invalid', 'true');
  expect(use).toBeDisabled();
  fireEvent.change(copy, {target: {value: 'Check the sources first.'}});
  expect(field).toHaveValue(draft);
  expect(use).toBeEnabled();
  fireEvent.click(use);
  await waitFor(() => expect(field).toHaveFocus());
  expect(field).toHaveValue('Check the sources first.');
  expect(posted).toEqual([]);
});

test('declining a suggestion leaves the other advice and one submit action for the original', async () => {
  const draft = 'Is @editor allowed to change this?';
  const {field, posted} = await openCheckStep({
    question: {noticed: true}, contact: {noticed: true, suggestion: 'Is change allowed?'},
  }, draft);
  fireEvent.click(screen.getByRole('button', {name: '(conv-check-decline)'}));
  await waitFor(() => expect(screen.getByText('(conv-check-dismissed)')).toHaveFocus());
  expect(field).toHaveValue(draft);
  expect(screen.getByText('(conv-check-question)')).toBeVisible();
  expect(screen.queryByText('Is change allowed?')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '(conv-composer-submit)'}));
  await waitFor(() => expect(posted).toEqual([draft]));
});
