import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {Link, MemoryRouter, useLocation, useNavigate} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import {App} from './app';
import {createQueryClient} from './query-client';
import {adminCatalogFixture, testMessages} from './test/handlers';
import {server} from './test/server';

test('renders a conversation lane from the API contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/real']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(screen.getByRole('status')).toHaveTextContent('Loading…');
  expect(await screen.findByRole('heading', {name: 'Needs attention'})).toBeVisible();
  expect(await screen.findByRole('link', {name: /Community strategy.*continue/}))
    .toHaveAttribute('href', '/c/community-strategy');
  expect(document.title).toBe('Consultations — Proto');
  expect(screen.getByRole('button', {name: 'Your consultations'})).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', {name: 'New consultations'}));
  expect(screen.getByText('No new consultations are open to you right now. You may still have consultations you joined earlier under Your consultations.')).toBeVisible();
});

test('keeps the current route painted while the next route loads', async () => {
  let releaseAdmin!: () => void;
  const adminReady = new Promise<void>((resolve) => { releaseAdmin = resolve; });
  server.use(http.get(
    new URL('/api/v1/admin', globalThis.location.origin).toString(),
    async () => {
      await adminReady;
      return HttpResponse.json({data: adminCatalogFixture()});
    },
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/consultations']}>
        <Link to="/site-admin">Open admin</Link>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  const currentHeading = await screen.findByRole('heading', {name: 'Needs attention'});
  fireEvent.click(screen.getByRole('link', {name: 'Open admin'}));

  expect(currentHeading).toBeVisible();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();

  releaseAdmin();
  // #479: the page is the site admin dashboard, at /site-admin since #538.
  expect(await screen.findByRole('heading', {name: 'Site admin dashboard'})).toBeVisible();
});

function BackLink() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate(-1)}>Back</button>;
}

test('a new page opens at its top; going back leaves the scroll to the browser', async () => {
  const scrollTo = vi.fn();
  vi.stubGlobal('scrollTo', scrollTo);
  vi.stubGlobal('scrollY', 1600);
  try {
    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter initialEntries={['/consultations']}>
          <Link to="/site-admin">Open admin</Link><BackLink />
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByRole('heading', {name: 'Needs attention'});
    expect(scrollTo).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('link', {name: 'Open admin'}));
    await screen.findByRole('heading', {name: 'Site admin dashboard'});
    expect(scrollTo).toHaveBeenCalledExactlyOnceWith(0, 0);

    fireEvent.click(screen.getByRole('button', {name: 'Back'}));
    await screen.findByRole('heading', {name: 'Needs attention'});
    expect(scrollTo).toHaveBeenCalledOnce();
  } finally {
    vi.unstubAllGlobals();
  }
});

test('matches the legacy pending-output dialog and restores focus', async () => {
  server.use(http.get(
    new URL('/api/v1/conversations', globalThis.location.origin).toString(),
    () => HttpResponse.json({data: {
      space: 'real',
      authenticated: true,
      groups: {
        needsAttention: [{
          slug: 'community-strategy', title: 'Community strategy',
          relationship: 'joined', participantState: 'needs_attention',
          pseudonym: 'quiet-otter', status: 'open', closedAt: null,
          phases: ['submission'], statementsRemaining: 4,
          scheduledTransition: null, reveal: null,
          outputs: [{
            key: 'initial-clustering', label: 'Initial clustering',
            status: 'provisional', symbol: 'initial-clustering',
            tooltip: 'After Explore phase: topic and participant clustering',
            pending: 'Initial clustering becomes available after Explore closes.',
            ready: false, href: '/c/community-strategy/outputs/initial-clustering',
          }],
          capabilities: {join: false, participate: true, moderate: false},
          links: {self: '/c/community-strategy', about: '/c/community-strategy/about'},
        }],
        caughtUp: [], inactive: [], archived: [], available: [], moderating: [],
      },
    }}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/real']}><App /></MemoryRouter></QueryClientProvider>);

  const trigger = await screen.findByRole('button', {name: 'After the Explore phase: topic and participant clustering'});
  fireEvent.click(trigger);
  const dialog = screen.getByRole('dialog', {name: 'Initial clustering'});
  expect(dialog).toBeVisible();
  expect(screen.getByRole('button', {name: 'Close output details'})).toHaveFocus();
  fireEvent.keyDown(document, {key: 'Escape'});
  expect(dialog).not.toBeVisible();
  expect(trigger).toHaveFocus();
});

test('runs site-wide administration without falling back to Jinja forms', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('heading', {name: 'Site admin dashboard'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Manage'})).toHaveAttribute('href', '/admin/conversations/7');
  // The settings page used to be reachable only by typing its URL.
  expect(screen.getByRole('link', {name: 'Settings'})).toHaveAttribute('href', '/admin/conversations/7/settings');
  // The Access column names the stored value in words instead of printing "public".
  expect(screen.getByRole('columnheader', {name: 'Access'})).toBeVisible();
  expect(screen.getByRole('cell', {name: 'Anyone with a Wikimedia account'})).toBeVisible();
  expect(screen.queryByText('invite_only')).not.toBeInTheDocument();
  expect(screen.getByRole('main')).toHaveClass('admin-shell__main');
  // #479: keyed with `admin-new-conv-heading`, whose English is "New consultation".
  expect(screen.getByRole('heading', {name: 'New consultation'})).toBeVisible();
  fireEvent.change(screen.getByLabelText('Wikimedia username'), {target: {value: 'Example editor'}});
  fireEvent.click(screen.getByRole('button', {name: 'Grant'}));
  await waitFor(() => expect(screen.getAllByText('Example editor')).toHaveLength(2));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

test('matches the legacy catalog error for an unknown global admin', async () => {
  server.use(http.post(
    new URL('/api/v1/admin/global-admin-grants', globalThis.location.origin).toString(),
    () => HttpResponse.json({
      error: {
        code: 'participant_not_found',
        message: 'That account must sign in once before it can be granted access.',
      },
    }, {status: 404}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin']}><App /></MemoryRouter></QueryClientProvider>);

  const username = await screen.findByLabelText('Wikimedia username');
  fireEvent.change(username, {target: {value: 'MissingEditor'}});
  fireEvent.click(screen.getByRole('button', {name: 'Grant'}));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'No account found for "MissingEditor". They must log in at least once first.',
  );
  expect(username).toHaveValue('MissingEditor');
  expect(username).toHaveAttribute('aria-invalid', 'true');
});

test('denied admin access shows the app\'s own access page, not a bare Forbidden', async () => {
  server.use(http.get(
    new URL('/api/v1/admin', globalThis.location.origin).toString(),
    () => HttpResponse.json({
      error: {code: 'forbidden', message: 'You do not have access to this resource.'},
    }, {status: 403}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('heading', {name: 'Not allowed', level: 1})).toBeVisible();
  expect(screen.getByText('You do not have access to this page.')).toBeVisible();
  expect(screen.queryByText(/read-protected or not readable by the server/)).toBeNull();
  expect(screen.getByRole('link', {name: '← back to home'})).toHaveAttribute('href', '/');
  expect(document.title).toBe('403 Not allowed — Proto');
});

test('advances a conversation from the server-described lifecycle console', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Community strategy'})).toBeVisible();
  expect(screen.getByText('You are in phase 1 of 3')).toBeVisible();
  const advance = screen.getByRole('button', {name: 'Move on to Explore →'});
  expect(advance).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', {name: /statement set and introduction/}));
  expect(advance).toBeEnabled();
  fireEvent.click(advance);

  expect(await screen.findByText('You are in phase 2 of 3')).toBeVisible();
  expect(screen.getByText('The final report is still unpublished.')).toBeVisible();
  // The sections stay one click away after the move, from the console's sidebar.
  expect(within(screen.getByRole('navigation', {name: 'Admin sections'}))
    .getByRole('link', {name: 'Content'})).toHaveAttribute('href', '/admin/conversations/7/statements');
});

test('the lifecycle console writes no setting of its own; the sidebar points at the page that does', async () => {
  // This test used to drive the console's own settings and recommendation-tier forms. Both
  // edited fields the settings page edits too, so they were removed; what is pinned now is
  // the absence. Both endpoints are wired to fail, so any surviving writer would be loud.
  let writes = 0;
  const refuse = () => {writes += 1; return HttpResponse.error();};
  server.use(
    http.put(
      new URL('/api/v1/admin/conversations/7/settings', globalThis.location.origin).toString(),
      refuse,
    ),
    http.put(
      new URL('/api/v1/admin/conversations/7/recommendation-tier', globalThis.location.origin).toString(),
      refuse,
    ),
  );
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter></QueryClientProvider>);

  await screen.findByRole('heading', {name: 'Community strategy'});
  // The settings page is reached from the console sidebar (the Overview's own card for it
  // went with the "Content & access" block).
  expect(within(screen.getByRole('navigation', {name: 'Admin sections'}))
    .getByRole('link', {name: 'Settings'})).toHaveAttribute('href', '/admin/conversations/7/settings');
  expect(screen.queryByRole('button', {name: /^Save( settings)?$/})).toBeNull();
  expect(screen.queryByRole('button', {name: 'Save recommendations'})).toBeNull();
  expect(screen.queryByLabelText('Complexity tier')).toBeNull();
  // The tier is still reported, as the fact the readiness checks are measured against.
  expect(screen.getByText(/Complexity tier/)).toBeVisible();
  expect(writes).toBe(0);
});

test('schedules and cancels a lifecycle transition', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter></QueryClientProvider>);
  await screen.findByRole('heading', {name: 'Community strategy'});
  fireEvent.change(screen.getByLabelText('Scheduled transition time in UTC'), {target: {value: '2030-01-02T12:30'}});
  fireEvent.click(screen.getByRole('button', {name: 'Set'}));
  expect(await screen.findByRole('button', {name: 'Edit'})).toBeVisible();
  expect(screen.getByRole('button', {name: 'Freeze'})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Cancel'}));
  expect(await screen.findByRole('button', {name: 'Set'})).toBeVisible();
});

test('repairs an advanced phase set through route-valid domain keys', async () => {
  vi.spyOn(globalThis, 'confirm').mockReturnValueOnce(true);
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter></QueryClientProvider>);
  await screen.findByRole('heading', {name: 'Community strategy'});
  fireEvent.click(screen.getByRole('button', {name: 'Advanced'}));
  fireEvent.click(screen.getByRole('checkbox', {name: /Argument mapping/}));
  fireEvent.click(screen.getByRole('checkbox', {name: /Informed opinion/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save phases'}));
  expect(await screen.findByText(/Enabled but not initialised/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Initialise Phase 6'}));
  expect(await screen.findByText(/Phase 6 Polis conversation:/)).toBeVisible();
});

test('pauses and resumes from the legacy lifecycle control', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter></QueryClientProvider>);
  await screen.findByRole('heading', {name: 'Community strategy'});
  fireEvent.click(screen.getByRole('button', {name: 'Pause'}));
  expect(await screen.findByRole('button', {name: 'Resume'})).toBeVisible();
  expect(screen.getByText(/Participants cannot respond until you resume/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Resume'}));
  expect(await screen.findByRole('button', {name: 'Pause'})).toBeVisible();
});

test('edits settings and legacy eligibility through one typed command', async () => {
  // #478: the bare .../settings path is the old URL and lands on Basics; the eligibility
  // fields are on Access. Both tabs PUT the one complete settings representation.
  // The eligibility fields show only under wiki-based access (#406 part b), so the stored
  // row here is wiki-based.
  server.use(http.get(new URL('/api/v1/admin/conversations/7/settings', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', introHtml: '<p>Shape the future.</p>', outroHtml: '', introMarkdown: 'Shape the future.', outroMarkdown: '', accessPolicy: 'invite_only', gated: true, gatingType: 'wiki_based', announce: false, information: false, resultsShared: false, showUsernames: false, accessRequestText: null, phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation', polisId: 'polis-community-strategy', reminderChannels: 'email', newStatementsClosed: false},
    recommendations: {tier: 'medium', tiers: [
      {key: 'simple', label: 'Simple topic', quantities: {seed_statements: 5, featured_statements: 8}},
      {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8, featured_statements: 15}},
      {key: 'complex', label: 'Complex topic', quantities: {seed_statements: 12, featured_statements: 24}},
    ]},
    eligibility: {configured: true, eventId: 'nlwiki-stemprocedure', label: 'Stemgerechtigd op nl.wikipedia', policy: null},
    capabilities: {edit: true, switchDemo: true}, accessChange: {roundStarted: false, peopleAffected: false}, links: {self: '/api/v1/admin/conversations/7/settings', lifecycle: '/admin/conversations/7'},
  }})));
  const access = render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/settings/access']}><App /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByRole('heading', {name: 'Settings', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Access'})).toBeNull();
  expect(screen.getByLabelText('Eligibility label')).toHaveValue('Stemgerechtigd op nl.wikipedia');
  const policy = await screen.findByRole('combobox', {name: 'Eligibility policy'});
  fireEvent.change(policy, {target: {value: 'movement'}});
  fireEvent.click(screen.getByRole('option', {name: /Not blocked anywhere in the movement/}));
  fireEvent.change(screen.getByLabelText('Eligibility label'), {target: {value: 'Experienced editors'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved'));
  access.unmount();

  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/settings']}><App /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByRole('heading', {name: 'Settings', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Basics'})).toBeNull();
  fireEvent.change(screen.getByLabelText('Title'), {target: {value: 'Updated strategy'}});
  fireEvent.click(screen.getByRole('radio', {name: /Complex topic/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved'));
});

test('deletes a verified empty conversation through a deliberate receipt flow', async () => {
  vi.spyOn(globalThis, 'confirm').mockReturnValueOnce(true);
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/termination']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('heading', {name: 'Delete conversation'})).toBeVisible();
  expect(screen.getByText('Valid votes').parentElement).toHaveTextContent('0');
  // The breadcrumb's way back is the site admin dashboard, where the receipt's link goes too
  // (links.admin, #538), and its separators are not read out.
  const crumbs = screen.getByRole('navigation', {name: 'Breadcrumb'});
  const crumbHref = within(crumbs).getByRole('link', {name: 'Site admin dashboard'}).getAttribute('href');
  expect(crumbHref).toBe('/site-admin');
  for (const separator of within(crumbs).getAllByText('/')) expect(separator).toHaveAttribute('aria-hidden', 'true');
  const deletion = screen.getByRole('button', {name: 'Permanently delete conversation'});
  expect(deletion).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Type Community strategy to confirm/), {
    target: {value: 'Community strategy'},
  });
  expect(deletion).toBeEnabled();
  fireEvent.click(deletion);

  expect(await screen.findByRole('heading', {name: 'Conversation deleted'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Return to admin panel'})).toHaveAttribute('href', '/site-admin');
  expect(screen.getByRole('link', {name: 'Return to admin panel'})).toHaveAttribute('href', crumbHref!);
});

test('moderates statements and imports approved seeds through typed commands', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/statements']}><App /></MemoryRouter></QueryClientProvider>);

  // #473: the old .../statements path redirects to Content > Statements, which is headed
  // like every other page of the section.
  expect(await screen.findByRole('heading', {name: 'Content', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Statements'})).toBeNull();
  // #473: the list is one row per statement behind the state switch, which opens on the
  // approved ones; the waiting statement is one click away.
  expect(screen.getByRole('button', {name: /^Show unmoderated/})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: /^Show unmoderated/}));
  expect(await screen.findByText('A participant proposal awaiting review.')).toBeVisible();
  // No help card or explanation on the page: labels, values and controls (#473 B5).
  expect(screen.queryByText(/How statement management works|seed-marked/)).toBeNull();
  // #478: the Approval control moved to Settings > Basics, so this page no longer owns it.
  expect(screen.queryByRole('radio', {name: /^Moderate every statement/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: /^Approve statement/}));
  // Approving takes the row out of the waiting list and into the approved one.
  await waitFor(() => expect(screen.queryByText('A participant proposal awaiting review.')).toBeNull());
  fireEvent.click(screen.getByRole('button', {name: /^Show approved/}));
  await waitFor(() => expect(screen.getByText('A participant proposal awaiting review.')).toBeVisible());

  fireEvent.change(screen.getByLabelText('Statements (one per line)'), {
    target: {value: 'First seed\nSecond seed'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Import statements'}));
  expect(await screen.findByText('2 statements imported.')).toBeVisible();

  fireEvent.change(screen.getByLabelText('Statement text (max 280 characters)'), {
    target: {value: 'A corrected seed'},
  });
  fireEvent.change(screen.getByLabelText(/Corrects statement/), {target: {value: '12'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add seed statement'}));
  expect((await screen.findAllByText('Seed statement added (recorded as a correction of #12).'))[0]).toBeVisible();
});

test('matches legacy featured-statement administration and commands', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/featured']}><App /></MemoryRouter></QueryClientProvider>);

  // #473: the old .../featured path redirects to Moderation > Featured, which is headed
  // like every other page of the section.
  expect(await screen.findByRole('heading', {name: 'Moderation', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Featured'})).toBeNull();
  expect(screen.getByRole('heading', {name: 'Confirmed (1)'})).toBeVisible();
  expect(screen.getByText('An approved seed statement.')).toBeVisible();
  expect(screen.getByText('A candidate preserving another viewpoint.')).toBeVisible();
  // The suggestions are the page's one table; the confirmed statements are rows.
  const candidates = screen.getByRole('table');
  // 3 agree + 1 disagree is below the floor: the split is withheld, only the total shows.
  expect(within(candidates).getAllByText('—')).toHaveLength(3);
  expect(candidates.querySelectorAll('.admin-num .sr-only')).toHaveLength(3);
  expect(within(candidates).getByText('6')).toBeVisible();
  expect(screen.queryByText(/divisiv/i)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: /^Confirm/}));
  await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());

  fireEvent.click(screen.getByRole('button', {name: /^Hide/}));
  await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
});

test('manages participant access in the distinct admin workspace', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/participants']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Content', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Participants'})).toBeNull();
  // The roster is a list of rows now, not a table (#473).
  const roster = within(screen.getByRole('main')).getByRole('listitem').closest('ul')!;
  expect(within(roster).getByText('Example editor')).toBeVisible();
  expect(screen.getByText('8 / 12')).toBeVisible();
  fireEvent.change(screen.getByLabelText(/^Reason \(optional\)/), {
    target: {value: 'Repeated disruption'},
  });
  fireEvent.click(screen.getByRole('button', {name: /^Block/}));

  expect(await screen.findByRole('button', {
    name: /^Unblock/,
  })).toBeVisible();
  expect(roster).toHaveTextContent('Example editor · Blocked since');
  expect(roster).toHaveTextContent('· Repeated disruption');
  await waitFor(() => expect(document.querySelector('[aria-live="polite"]')).toHaveTextContent(
    'Participant blocked in this consultation.',
  ));
});

test('resolves a privacy-safe moderation item through the typed contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/moderation']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  // #473: the old /moderation path redirects to Moderation > Flags. The page no longer
  // carries the flagger-identity paragraph (quiet screens: no explanatory sentences), and
  // the row is the flagged text with the reason as its suffix, so no target label is
  // printed; one "Mark as handled" closes it, with an optional note.
  expect(await screen.findByRole('heading', {name: 'Moderation', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Flags'})).toBeNull();
  expect(screen.getByText('A statement containing private information.')).toBeVisible();
  // The reason is a muted suffix on the flagged text, not a field of its own.
  expect(screen.getByText(/Privacy violation/)).toHaveClass('admin-row__suffix');
  fireEvent.click(screen.getByRole('button', {name: /^Mark as handled/}));

  expect(await screen.findByText('No open flags.', {}, {timeout: 5_000})).toBeVisible();
  await waitFor(() => expect(document.querySelector('[aria-live="polite"]'))
    .toHaveTextContent('Flag marked as handled.'));
});

/** Serves settings whose answer to who gets in is the invitation list: the Invitations tab
 *  offers its add form only then. */
function serveInvitationListSettings() {
  server.use(http.get(
    new URL('/api/v1/admin/conversations/7/settings', globalThis.location.origin).toString(),
    () => HttpResponse.json({data: {
      conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', introHtml: '<p>Shape the future.</p>', outroHtml: '', introMarkdown: 'Shape the future.', outroMarkdown: '', accessPolicy: 'invite_only', gated: true, gatingType: 'invite_only', announce: false, information: false, resultsShared: false, showUsernames: false, accessRequestText: null, phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation', polisId: 'polis-community-strategy', reminderChannels: 'email', newStatementsClosed: false},
      recommendations: {tier: 'medium', tiers: [
        {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8, featured_statements: 15}},
      ]},
      eligibility: {configured: false, eventId: '', label: null, policy: null},
      capabilities: {edit: true, switchDemo: true}, accessChange: {roundStarted: false, peopleAffected: false}, links: {self: '/api/v1/admin/conversations/7/settings', lifecycle: '/admin/conversations/7'},
    }}),
  ));
}

test('adds and removes invitations through convergent admin commands', async () => {
  serveInvitationListSettings();
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/invitations']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  // #478: .../invitations is an old path that redirects to the Invitations tab, which is
  // headed by the section like every other Settings tab, and no heading repeats the tab.
  expect(await screen.findByRole('heading', {name: 'Settings', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Invitations'})).toBeNull();
  expect(screen.getByRole('heading', {name: 'Add invitations', level: 2})).toBeVisible();
  // With the invitation list in effect the form works, and there is no reason line.
  expect(screen.getByLabelText('Wikimedia usernames (one per line)')).toBeEnabled();
  expect(screen.queryByText(/^Not available:/)).toBeNull();
  // The access policy is the Access tab's to say: no "Access policy:" line here, and the
  // stored value never reaches the page.
  expect(screen.queryByText(/Access policy:/)).toBeNull();
  expect(screen.queryByText('invite_only', {exact: false})).not.toBeInTheDocument();
  expect(screen.getByText('Existing editor')).toBeVisible();
  // No count line repeating the list: each row says its own state, in words.
  expect(screen.queryByText(/invited ·/)).not.toBeInTheDocument();
  const existingRow = screen.getByText('Existing editor').closest('li');
  expect(existingRow).toHaveTextContent('Existing editor · Signed in');
  fireEvent.change(screen.getByLabelText('Wikimedia usernames (one per line)'), {
    target: {value: 'New editor\nNew editor'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Add invitations'}));

  expect(await screen.findByText('New editor')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(
    '1 invitation added. 1 name was not added: already on the list, or typed twice.',
  ));
  const newEditorRow = screen.getByText('New editor').closest('li');
  expect(newEditorRow).not.toBeNull();
  expect(newEditorRow).toHaveTextContent('New editor · Not signed in yet');
  fireEvent.click(within(newEditorRow!).getByRole('button', {
    name: 'Remove invitation for New editor',
  }));
  expect(await screen.findByText('No invitations yet.')).toBeVisible();
  expect(screen.getByText('No invitations yet.')).toHaveClass('admin-empty');
});

test('greys out adding invites while access is not the invitation list, and says why', async () => {
  // With any other answer to who gets in, an added invite would admit nobody: the form is
  // shown disabled, with one line naming the access policy in effect, linked from both of
  // its controls. The stored invitations stay listed, each with its remove button.
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/invitations']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByText('Existing editor')).toBeVisible();
  expect(screen.getByRole('heading', {name: 'Add invitations', level: 2})).toBeVisible();
  const reason = screen.getByText('The invitation list is not in effect: access is set to “Anyone with a Wikimedia account”.');
  const textarea = screen.getByLabelText('Wikimedia usernames (one per line)');
  const add = screen.getByRole('button', {name: 'Add invitations'});
  expect(textarea).toBeDisabled();
  expect(add).toBeDisabled();
  expect(textarea).toHaveAttribute('aria-describedby', reason.id);
  expect(add).toHaveAttribute('aria-describedby', reason.id);
  expect(screen.queryByText(/Invites only take effect/)).toBeNull();
  expect(screen.getByRole('button', {name: 'Remove invitation for Existing editor'})).toBeEnabled();
});

test('keeps the typed invitation list and says the save failed at the form', async () => {
  serveInvitationListSettings();
  server.use(http.put(
    new URL(
      '/api/v1/admin/conversations/7/invitations',
      globalThis.location.origin,
    ).toString(),
    () => HttpResponse.json({
      error: {code: 'save_failed', message: 'The invitations could not be saved safely.'},
    }, {status: 503}),
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/invitations']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  const input = await screen.findByLabelText('Wikimedia usernames (one per line)');
  fireEvent.change(input, {target: {value: 'New editor'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add invitations'}));

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('The command could not be completed.');
  // At the form, under its button: a form's result is not a toast.
  expect(alert.closest('form')).not.toBeNull();
  expect(alert.closest('.admin-shell__notices')).toBeNull();
  expect(input).toHaveValue('New editor');
});

test('replaces a conversation role set from the admin workspace', async () => {
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/admin/conversations/7/roles']}><App /></MemoryRouter></QueryClientProvider>);
  // #478: Roles is a Settings tab; its own "Conversation roles" heading went with the old
  // layout, no heading repeats the tab name, and the roster is an h2 under the h1.
  const assigned = await screen.findByRole('heading', {name: 'Assigned (1)', level: 2});
  expect(screen.getByRole('heading', {name: 'Settings', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Roles'})).toBeNull();
  // The roster's own row, not the username in the console's top bar.
  const roster = assigned.closest('section')!;
  expect(within(roster).getByRole('listitem')).toHaveTextContent('Example editor');
  fireEvent.change(screen.getByLabelText('Participant'), {target: {value: '23'}});
  fireEvent.click(screen.getByRole('checkbox', {name: 'Organizer'}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  expect(await screen.findByRole('status')).toHaveTextContent('Settings saved.');
  expect(within(roster).getByRole('listitem')).toHaveTextContent('Example editor · Moderator, Organizer');
});

function LocationProbe() {
  const location = useLocation();
  return <output aria-label="client location">{location.pathname}</output>;
}

test.each([
  ['/admin/conversations/7/invites', '/admin/conversations/7/settings/invitations'],
  ['/admin/conversations/7/roles', '/admin/conversations/7/settings/roles'],
  // The /app/admin group redirects into the canonical /admin group.
  ['/app/admin/conversations/7/invitations', '/admin/conversations/7/settings/invitations'],
  ['/app/admin/conversations/7/roles', '/admin/conversations/7/settings/roles'],
])('the old path %s redirects to the Settings tab %s', async (source, target) => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[source]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await waitFor(() => expect(screen.getByLabelText('client location')).toHaveTextContent(target));
  expect(screen.getByLabelText('client location').textContent).toBe(target);
});

test.each([
  ['invitations', 'Invitations'],
  ['vouchers', 'Access codes'],
  ['roles', 'Roles'],
  ['beta', 'Beta'],
])('the Settings tab …/settings/%s is routed to its page', async (tab, heading) => {
  // Guards the routes themselves: a later change that drops one would fall through to the
  // not-found route instead.
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[`/admin/conversations/7/settings/${tab}`]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  // The strip's current tab names the page; no heading repeats it.
  expect(screen.queryByRole('heading', {name: heading})).toBeNull();
  expect(screen.getByRole('navigation', {name: 'Settings'})
    .querySelectorAll('[aria-current="page"]')).toHaveLength(1);
});

test.each([
  ['/admin/conversations/7/flags', '/admin/conversations/7/moderation/flags'],
  ['/admin/conversations/7/featured', '/admin/conversations/7/moderation/featured'],
  // The /app/admin group's flags page was called moderation.
  ['/app/admin/conversations/7/moderation', '/admin/conversations/7/moderation/flags'],
  ['/app/admin/conversations/7/featured', '/admin/conversations/7/moderation/featured'],
])('the old path %s redirects to the Moderation page %s', async (source, target) => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[source]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await waitFor(() => expect(screen.getByLabelText('client location')).toHaveTextContent(target));
  expect(screen.getByLabelText('client location').textContent).toBe(target);
});

test.each([
  ['/admin', 'queue', 'Queue'],
  ['/admin', 'flags', 'Flags'],
  ['/admin', 'featured', 'Featured'],
  ['/admin', 'people', 'People'],
  ['/app/admin', 'queue', 'Queue'],
  ['/app/admin', 'flags', 'Flags'],
  ['/app/admin', 'featured', 'Featured'],
  ['/app/admin', 'people', 'People'],
])('%s/conversations/7/moderation/%s is routed to its page', async (group, page, heading) => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[`${group}/conversations/7/moderation/${page}`]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Moderation', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  expect(screen.queryByRole('heading', {name: heading})).toBeNull();
  expect(within(screen.getByRole('navigation', {name: 'Moderation'})).getByRole('link', {name: heading}))
    .toHaveAttribute('aria-current', 'page');
});

test.each([
  ['/admin/conversations/7/statements', '/admin/conversations/7/content/statements'],
  ['/admin/conversations/7/participants', '/admin/conversations/7/content/participants'],
  // The /app/admin group redirects into the canonical /admin group.
  ['/app/admin/conversations/7/statements', '/admin/conversations/7/content/statements'],
  ['/app/admin/conversations/7/participants', '/admin/conversations/7/content/participants'],
])('the old path %s redirects to the Content page %s', async (source, target) => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[source]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await waitFor(() => expect(screen.getByLabelText('client location')).toHaveTextContent(target));
  expect(screen.getByLabelText('client location').textContent).toBe(target);
});

test.each([
  ['/admin', 'statements', 'Statements'],
  ['/admin', 'participants', 'Participants'],
  ['/app/admin', 'statements', 'Statements'],
  ['/app/admin', 'participants', 'Participants'],
])('%s/conversations/7/content/%s is routed to its page', async (group, page, heading) => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[`${group}/conversations/7/content/${page}`]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Content', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  expect(screen.queryByRole('heading', {name: heading})).toBeNull();
  expect(within(screen.getByRole('navigation', {name: 'Content'})).getByRole('link', {name: heading}))
    .toHaveAttribute('aria-current', 'page');
  // Routed, not redirected: the page renders at the path it was asked for.
  expect(screen.getByLabelText('client location').textContent)
    .toBe(`${group}/conversations/7/content/${page}`);
});

test('renders a conversation record from the generated API contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/about']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'About Community strategy'})).toBeVisible();
  expect(screen.getByText('Shape the next chapter together.')).toBeVisible();
  expect(screen.getByText('quiet-otter')).toBeVisible();
  expect(screen.getByRole('heading', {name: 'Your contributions'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Return to conversation'}))
    .toHaveAttribute('href', '/c/community-strategy');
});

test('requires deliberate confirmation before permanently revealing identity', async () => {
  const revealed = vi.fn();
  server.use(http.post(
    new URL('/api/v1/conversations/community-strategy/identity-reveal', globalThis.location.origin).toString(),
    async ({request}) => {
      revealed(await request.json());
      return HttpResponse.json({
        data: {
          slug: 'community-strategy', title: 'Community strategy', state: 'revealed',
          pseudonym: 'quiet-otter', wikimediaUsername: 'Example editor', publicUsername: 'Example editor',
          timeline: {closedAt: '2026-06-01T12:00:00Z', opensAt: '2026-07-01T12:00:00Z', closesAt: '2026-07-31T12:00:00Z', nextBoundaryAt: null, daysRemaining: 0},
          capabilities: {revealIdentity: false},
          links: {self: '/api/v1/conversations/community-strategy/identity-reveal', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
        },
      }, {status: 201});
    },
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/identity-reveal']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {
    name: 'Permanently link quiet-otter to your Wikimedia username?',
  })).toBeVisible();
  const submit = screen.getByRole('button', {name: 'Yes, link my identity'});
  expect(submit.closest('form')).not.toHaveAttribute('action');
  expect(submit.closest('form')).not.toHaveAttribute('method');
  fireEvent.click(submit);
  expect(revealed).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(submit);

  await waitFor(() => expect(revealed).toHaveBeenCalledWith({confirm: true}));
});

test('joins a conversation through the typed command', async () => {
  const joined = vi.fn();
  server.use(http.post(
    new URL('/api/v1/conversations/community-strategy/participation', globalThis.location.origin).toString(),
    async ({request}) => {
      joined(await request.json());
      return HttpResponse.json({
        data: {
          pseudonym: 'quiet-otter',
          notifications: {email: false, talkPage: false},
          links: {conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
        },
      }, {status: 201});
    },
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/join']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Community strategy'})).toBeVisible();
  const joinButton = screen.getByRole('button', {name: 'Join consultation as quiet-otter →'});
  expect(joinButton.closest('form')).not.toHaveAttribute('action');
  expect(joinButton.closest('form')).not.toHaveAttribute('method');
  fireEvent.click(screen.getByRole('checkbox', {name: /I understand that my responses/}));
  fireEvent.click(joinButton);

  // The tick travels with the join: the server refuses a join without it (#341).
  await waitFor(() => expect(joined).toHaveBeenCalledWith({
    pseudonym: 'quiet-otter',
    notifyEmail: false,
    notifyTalkPage: false,
    consent: true,
  }));
});

test('votes in Explore through the wiki-polis API contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));

  // text-transform is visual only, so the DOM text -- and what a screen reader reads -- is
  // sentence case. Asserting on it keeps the casing a CSS concern, not a message one.
  expect(await screen.findByText('Your response: Agree', {selector: '#voted-label'})).toBeVisible();
  expect(screen.getByRole('button', {name: /Next statement/})).toBeVisible();
});

test('records a pass and opens the legacy post-vote choices', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Pass'}));

  expect(await screen.findByText('Your response: Pass', {selector: '#voted-label'})).toBeVisible();
  expect(screen.getByText('What now?')).toBeVisible();
  expect(screen.getByRole('button', {name: /Suggest different wording/})).toBeVisible();
});

test('renders intermediate results through the typed workspace contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('tab', {name: 'Intermediate results'}));

  expect(await screen.findByRole('heading', {name: /Results.*12 participants/})).toBeVisible();
  expect(screen.getByText(/Small sample:/)).toBeVisible();
  expect(screen.getByText('Areas of broad consensus')).toBeVisible();
  expect(screen.getByText('1 opinion group found')).toBeVisible();
  // Before the final report a percentage is a band: both edges, never one whole percent.
  const shares = [...document.querySelectorAll('.results-pct')].map((node) => node.textContent ?? '');
  expect(shares).toHaveLength(3);
  expect(shares[0]).toMatch(/80%.*90%/);
});

test('completes informed voting through the legacy workspace panel', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/informed-voting']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByText(
    'Regional communities should share infrastructure funding.',
  )).toHaveClass('p6-statement-text');
  expect(screen.getByText(/reduces duplicated maintenance/)).toBeVisible();
  expect(screen.getByText(/independent budgets/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: 'Agree'}));

  // The confirmation first; then the finished deck gives way to the completion panel.
  expect(await screen.findByRole('alert')).toHaveTextContent('Agreed');
  expect(await screen.findByRole('heading', {
    name: "You've given your informed opinion.",
  })).toBeVisible();
  expect(screen.getByText(/responses are recorded under pseudonym/)).toHaveTextContent('quiet-otter');
});

test('opens the preliminary tab from the canonical report link', async () => {
  server.use(
    http.get(
      new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
      () => HttpResponse.json({data: {
        slug: 'community-strategy', title: 'Community strategy',
        publication: 'preliminary', resultsAvailable: true,
        openedAt: '2026-05-01T12:00:00Z', closedAt: null,
        context: {phase: 'Informed voting', status: 'provisional', method: 'Live comparison.'},
        participation: {initialRound: null, informedRound: 22, matchedRounds: null},
        dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 10},
        moderation: {excludedStatements: 0, excludedParticipants: 0},
        statements: [{
          statementId: 131,
          featuredStatementId: 31,
          statement: 'Regional communities should share infrastructure funding.',
          originalStatement: null,
          initial: null,
          informed: {counts: null, percentages: {agree: {lower: 70, upper: 80}, pass: {lower: 20, upper: 30}, disagree: {lower: 10, upper: 20}}, belowFloor: false},
          number: null, agreementShift: null, clearMajority: {round: 'informed', side: 'for'},
          viewerChoice: 'agree',
          viewerGroupChoice: null,
          viewerMatchesGroup: null,
          personalDelta: null,
        }],
        opinionGroups: [],
        viewer: {participating: true, pseudonym: 'quiet-otter', revealState: null},
        links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
      }}),
    ),
    http.get(
      new URL('/api/v1/conversations/community-strategy/workspace', globalThis.location.origin).toString(),
      () => HttpResponse.json({data: {
        slug: 'community-strategy', title: 'Community strategy', space: 'real', status: 'open',
        descriptionHtml: null, outroHtml: null,
        viewer: {state: 'participant', pseudonym: 'quiet-otter'},
        spaceWarning: null, scheduledTransition: null, cleanup: false,
        tabs: [
          {key: 'results', label: 'Intermediate results', dataHref: '/api/v1/conversations/community-strategy/intermediate-results'},
          {key: 'p6-results', label: 'Preliminary results', dataHref: '/api/v1/conversations/community-strategy/results'},
        ],
        defaultTab: 'results', reveal: null,
        statementContribution: {unlockAfter: 10, quota: 3, used: 0},
        capabilities: {participate: true, moderate: false},
        links: {self: '/api/v1/conversations/community-strategy/workspace', conversation: '/c/community-strategy', about: '/c/community-strategy/about', join: '/accept/community-strategy', intermediateResults: '/api/v1/conversations/community-strategy/intermediate-results', results: '/api/v1/conversations/community-strategy/results'},
      }}),
    ),
  );

  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/c/community-strategy/report']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('tab', {name: 'Preliminary results'})).toHaveAttribute('aria-selected', 'true');
  expect(await screen.findByRole('heading', {name: testMessages['report-clear-majority']!})).toBeVisible();
  expect(screen.getByRole('heading', {name: 'Most divisive'})).toBeVisible();
  // No cross-round comparison table before close. The support line's own table (#229)
  // is the text form of that line, for the informed round alone.
  expect(document.querySelector('.report-table')).toBeNull();
  // One label per ranked row, each with the edges of the agree and the pass band.
  const labels = [...document.querySelectorAll('.p6-bar-label')].map((node) => node.textContent ?? '');
  expect(labels).toHaveLength(2);
  for (const label of labels) expect(label).toMatch(/70%.*80%.*20%.*30%/);
  // No "Yours" line in the ranked rows; own answers are on the support line, and only
  // when the server says it sent them (personalLens).
  expect(document.querySelector('.p6-my-vote')).toBeNull();
  expect(document.querySelector('.lens-mark--plain')).not.toBeNull();
});

test('a signed-in visitor who has not joined sees why the report is withheld, not a blank page', async () => {
  server.use(http.get(
    new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'forbidden', message: 'Server-side English that must not reach the page.'}}, {status: 403}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/c/community-strategy/report']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByText(testMessages['results-join-required']!)).toBeVisible();
  expect(document.body.textContent).not.toContain('Server-side English');
});

test('the withheld report sits in the page container and links to the join page', async () => {
  server.use(http.get(
    new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'forbidden', message: 'Server-side English that must not reach the page.'}}, {status: 403}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/c/community-strategy/report']}><App /></MemoryRouter></QueryClientProvider>);

  const message = await screen.findByText(testMessages['results-join-required']!);
  expect(message.closest('.container')).not.toBeNull();
  expect(screen.getByRole('link', {name: testMessages['home-action-join']!})).toHaveAttribute('href', '/accept/community-strategy');
});

test('a signed-in visitor who has not joined sees why the moderation log is withheld, not a blank page', async () => {
  server.use(http.get(
    new URL('/api/v1/conversations/community-strategy/moderation-log', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'forbidden', message: 'Server-side English that must not reach the page.'}}, {status: 403}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/c/community-strategy/moderation-log']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByText(testMessages['results-join-required']!)).toBeVisible();
  expect(document.body.textContent).not.toContain('Server-side English');
});

test('before the results open the report route says so, not a blank page', async () => {
  server.use(http.get(
    new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'conflict', message: 'Server-side English that must not reach the page.'}}, {status: 409}),
  ));
  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/c/community-strategy/report']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByText(testMessages['results-not-open']!)).toBeVisible();
  expect(document.body.textContent).not.toContain('Server-side English');
});

test('stays usable when the message catalogue is unavailable', async () => {
  // The catalogue wraps every route. If a failure there could block, a rate-limited or
  // briefly-broken endpoint would take the whole product down rather than degrade it.
  server.use(
    http.get(
      new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
      () => new HttpResponse('rate limited', {status: 429}),
    ),
  );

  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );

  // The lane still renders from its own contract; its copy degrades to visible keys, which
  // is ugly but usable -- the alternative is a page stuck on a loading state.
  expect(await screen.findByRole('heading', {name: 'home-section-needs-attention'}, {timeout: 5000})).toBeVisible();
  expect(screen.getByRole('link', {name: /Community strategy/})).toHaveAttribute('href', '/c/community-strategy');
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument();
});

test('renders preliminary results from the message catalogue, not from source literals', async () => {
  // The decisive i18n test: serve deliberately different English for the report keys. If the
  // component were still holding literals, these assertions could not pass.
  server.use(
    http.get(
      new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
      () => HttpResponse.json({
        ...testMessages,
        'conv-preliminary-results-intro': 'CATALOGUE SINGLE-ROUND INTRO',
        'report-response-floor': 'CATALOGUE MINIMUM $1',
        'conv-preliminary-methodology': 'CATALOGUE BANDS',
        'report-clear-majority': 'CATALOGUE CLEAR MAJORITY',
        'report-most-divisive': 'CATALOGUE CONTENTION',
        'report-bar-shares-no-count': '$1 in favour, $2 against and $3 abstaining',
        'results-percent-band': '$1 UP TO $2',
        'conv-participant-count': '$1 {{PLURAL:$1|voter|voters}}',
      }),
    ),
    http.get(
      new URL('/api/v1/conversations/community-strategy/results', globalThis.location.origin).toString(),
      () => HttpResponse.json({data: {
        slug: 'community-strategy', title: 'Community strategy',
        publication: 'preliminary', resultsAvailable: true,
        openedAt: '2026-05-01T12:00:00Z', closedAt: null,
        context: {phase: 'Informed voting', status: 'provisional', method: 'Live comparison.'},
        participation: {initialRound: null, informedRound: 22, matchedRounds: null},
        dataAvailability: {detailedCounts: true, opinionGroups: false, personalLens: false, responseFloor: 10},
        moderation: {excludedStatements: 0, excludedParticipants: 0},
        statements: [{
          statementId: 131,
          featuredStatementId: 31,
          statement: 'Regional communities should share infrastructure funding.',
          originalStatement: null,
          initial: null,
          informed: {counts: null, percentages: {agree: {lower: 70, upper: 80}, pass: {lower: 20, upper: 30}, disagree: {lower: 10, upper: 20}}, belowFloor: false},
          number: null, agreementShift: null, clearMajority: {round: 'informed', side: 'for'},
          viewerChoice: 'agree',
          viewerGroupChoice: null,
          viewerMatchesGroup: null,
          personalDelta: null,
        }],
        opinionGroups: [],
        viewer: {participating: true, pseudonym: 'quiet-otter', revealState: null},
        links: {self: '/api/v1/conversations/community-strategy/results', conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
      }}),
    ),
    http.get(
      new URL('/api/v1/conversations/community-strategy/workspace', globalThis.location.origin).toString(),
      () => HttpResponse.json({data: {
        slug: 'community-strategy', title: 'Community strategy', space: 'real', status: 'open',
        descriptionHtml: null, outroHtml: null,
        viewer: {state: 'participant', pseudonym: 'quiet-otter'},
        spaceWarning: null, scheduledTransition: null, cleanup: false,
        tabs: [
          {key: 'informed-voting', label: 'Informed vote', dataHref: '/api/v1/conversations/community-strategy/informed-voting'},
          {key: 'p6-results', label: 'Preliminary results', dataHref: '/api/v1/conversations/community-strategy/results'},
        ],
        defaultTab: 'informed-voting', reveal: null,
        statementContribution: {unlockAfter: 10, quota: 3, used: 0},
        capabilities: {participate: true, moderate: false},
        links: {self: '/api/v1/conversations/community-strategy/workspace', conversation: '/c/community-strategy', about: '/c/community-strategy/about', join: '/accept/community-strategy', informedVoting: '/api/v1/conversations/community-strategy/informed-voting', results: '/api/v1/conversations/community-strategy/results'},
      }}),
    ),
  );

  render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/app/conversations/community-strategy/results']}><App /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('tab', {name: 'Preliminary results'})).toBeVisible();
  // Section headings and the single-round explanation resolve through the catalogue.
  expect(await screen.findByRole('heading', {name: 'CATALOGUE CLEAR MAJORITY'})).toBeVisible();
  expect(screen.getByRole('heading', {name: 'CATALOGUE CONTENTION'})).toBeVisible();
  expect(screen.getByText('CATALOGUE SINGLE-ROUND INTRO CATALOGUE MINIMUM 10')).toBeVisible();
  const methodology = screen.getByText('CATALOGUE BANDS');
  expect(methodology).not.toBeVisible();
  fireEvent.click(screen.getByRole('heading', {name: 'Methodology'}).closest('summary')!);
  expect(methodology).toBeVisible();
  // $1/$2 substitution, and the original English is gone
  expect(screen.getAllByText('70% UP TO 80% in favour, 10% UP TO 20% against and 20% UP TO 30% abstaining')).toHaveLength(2);
  expect(document.body.textContent).not.toContain(' agree · ');
  // {{PLURAL:}} selects the plural form for 22 participants
  expect(screen.getByText('22 voters')).toBeVisible();
});

test('renders the legacy final report from the typed results contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/results']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Community strategy'})).toBeVisible();
  expect(screen.getByText('Final')).toBeVisible();
  expect(screen.getByText('Final · published on 1 Jul 2026')).toBeVisible();
  // This statement is in neither ranked list. The reading guide uses its actual
  // shift and both rounds' bars to illustrate a statement card.
  const examples = screen.getByRole('heading', {name: 'Reading the figures'}).closest('summary')!;
  const guide = within(examples.closest('details')!);
  expect(guide.getByText('+10')).not.toBeVisible();
  fireEvent.click(examples);
  expect(guide.getByText('+10')).toBeVisible();
  expect(guide.getByTitle('Agree 60% · No opinion 15% · Disagree 25%')).toBeVisible();
  expect(guide.getByTitle('Agree 70% · No opinion 20% · Disagree 10%')).toBeVisible();
  expect(screen.getByRole('heading', {name: /^Opinion groups/})).toBeVisible();
  expect(screen.getByText(/recorded under pseudonym/)).toHaveTextContent('quiet-otter');
});

test('submits clearer wording through the idempotent statement contract', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Pass'}));
  fireEvent.click(await screen.findByRole('button', {name: /Suggest different wording/}));

  const text = screen.getByRole('textbox', {name: 'Suggest different wording'});
  expect(text).toHaveValue('Our movement should invest more in shared technical infrastructure.');
  fireEvent.change(text, {target: {value: 'Invest together in shared technical infrastructure.'}});
  fireEvent.click(screen.getByRole('button', {name: 'Submit'}));

  expect(await screen.findByText('Proposed — heading to moderation')).toBeVisible();
});

test('a rewording identical to an existing statement says it is already in the consultation', async () => {
  server.use(http.post(
    new URL('/api/v1/conversations/community-strategy/statements', globalThis.location.origin).toString(),
    () => HttpResponse.json({
      error: {code: 'statement_exists', message: 'Server-side English that must not reach the page.'},
    }, {status: 409}),
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Pass'}));
  fireEvent.click(await screen.findByRole('button', {name: /Suggest different wording/}));
  // The server refuses it as a duplicate; only the server can know what is already there.
  fireEvent.change(screen.getByRole('textbox', {name: 'Suggest different wording'}), {
    target: {value: 'Invest together in shared technical infrastructure.'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Submit'}));

  // Catches a duplicate refused upstream reaching the participant as "please try again":
  // resending the same wording can never succeed.
  const alert = await screen.findByText(
    'This statement already exists. Duplicates are not allowed.',
  );
  expect(alert).toHaveAttribute('role', 'alert');
  expect(screen.queryByText('Could not submit statement. Please try again.')).toBeNull();
  expect(document.body).not.toHaveTextContent('Server-side English that must not reach the page.');
});

test('submits a new statement from the Explore loop', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Agree'}));
  fireEvent.click(await screen.findByRole('button', {name: /Propose a new statement/}));
  fireEvent.change(screen.getByRole('textbox', {name: 'Propose a new statement'}), {
    target: {value: 'Regional communities should share maintenance funding.'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Submit'}));

  expect(await screen.findByText('Proposed — heading to moderation')).toBeVisible();
});

test('freezes a statement attempt when the upstream outcome is unknown', async () => {
  server.use(http.post(
    new URL('/api/v1/conversations/community-strategy/statements', globalThis.location.origin).toString(),
    ({request}) => {
      expect(request.headers.get('Idempotency-Key')).toMatch(/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/);
      expect(request.headers.get('X-CSRFToken')).toBe('test-csrf-token');
      return HttpResponse.json({
        error: {
          code: 'command_outcome_unknown',
          message: 'The statement may have reached the voting service. Do not retry with a new key.',
        },
      }, {status: 502});
    },
  ));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', {name: 'Pass'}));
  fireEvent.click(await screen.findByRole('button', {name: /Propose a new statement/}));
  fireEvent.change(screen.getByRole('textbox', {name: 'Propose a new statement'}), {
    target: {value: 'A statement with an uncertain outcome.'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Submit'}));

  // The catalogue's warning, not the server's developer-facing message (rule 4). It has to
  // say not to start over, since a fresh composer means a fresh key and a possible duplicate.
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(testMessages['conv-err-outcome-unknown']!);
  expect(alert).not.toHaveTextContent('may have reached the voting service');
  expect(screen.getByRole('textbox', {name: 'Propose a new statement'})).toBeEnabled();
  expect(screen.getByRole('button', {name: 'Submit'})).toBeEnabled();
});

test('renders explicit argument contribution states and submits through the typed API', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/arguments']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByText(
    'Our movement should invest more in shared technical infrastructure.',
  )).toBeVisible();
  expect(screen.getByText('In favour: to do · Against: done')).toBeVisible();
  expect(screen.getByText('Opens after step 1')).toBeVisible();

  fireEvent.click(screen.getByRole('button', {name: 'Add your argument in favour'}));
  const forArgument = screen.getByRole('textbox', {name: 'Your argument in favour'});
  fireEvent.change(forArgument, {
    target: {value: 'Shared maintenance reduces duplicated work.'},
  });
  fireEvent.click(within(forArgument.closest('form')!).getByRole('button', {name: 'Submit argument'}));

  expect(await screen.findByText('You added one argument in favour')).toBeVisible();
  expect(screen.getByRole('tab', {name: 'Explore'})).toBeVisible();
});

test('reports a statement through the legacy inline disclosure', async () => {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/explore']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  const flagTrigger = await screen.findByLabelText('Flag this statement for moderator review');
  fireEvent.click(flagTrigger);
  fireEvent.change(screen.getByRole('combobox', {name: 'Reason'}), {
    target: {value: 'other'},
  });
  fireEvent.change(screen.getByRole('textbox', {name: 'Details'}), {
    target: {value: 'The wording could be interpreted in two incompatible ways.'},
  });
  fireEvent.click(screen.getByRole('button', {name: 'Send'}));

  expect(await screen.findByText('Thanks for reporting this. A moderator will look at it.')).toBeVisible();
});
