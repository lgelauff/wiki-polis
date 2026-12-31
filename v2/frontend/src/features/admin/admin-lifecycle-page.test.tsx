import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminCatalogPage} from './admin-catalog-page';
import {AdminLifecyclePage} from './admin-lifecycle-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {phaseAdvanceFixture, testMessages} from '../../test/handlers';

type Lifecycle = components['schemas']['AdminLifecycle'];

const LIFECYCLE_URL = new URL('/api/v1/admin/conversations/7', globalThis.location.origin).toString();
const TERMINATION_URL = new URL('/api/v1/admin/conversations/7/termination', globalThis.location.origin).toString();
const ARCHIVE_URL = new URL('/api/v1/admin/conversations/7/archive', globalThis.location.origin).toString();
const SCHEDULE_URL = new URL('/api/v1/admin/conversations/7/schedule', globalThis.location.origin).toString();

/** An active consultation mid-route: one unmet readiness check, live statistics from an
 *  informed-voting round, and the advanced controls visible. Enough branches in one
 *  fixture to cover parameters, plurals, inline markup and aria labels. */
const lifecycle: Lifecycle = {
  labels: [], automaticLabels: {phases: [], sizes: null},
  conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', accessPolicy: 'public', status: 'active', publication: 'not_applicable', closedAt: null, identityReveal: null},
  operator: {roleLabel: 'Global admin'},
  phase: {linear: true, currentIndex: 1, activeKeys: ['submission'], steps: [
    {key: 'preparation', label: 'Preparation', effect: 'Configure and seed the conversation.', state: 'completed'},
    {key: 'submission', label: 'Explore', effect: 'Participants submit and vote on statements.', state: 'current'},
    {key: 'public_results', label: 'Report', effect: 'Prepare and publish final results.', state: 'upcoming'},
  ], transition: {source: {key: 'submission', label: 'Explore'}, target: {key: 'argument_mapping', label: 'Arguments'}, consequence: {opens: 'Argument submission', closes: 'Statement submission'}, preconditions: [
    {id: 'moderated', label: 'Every statement has been moderated', met: false, note: '3 pending'},
  ], requiresPhase6Initialization: false, showPauseGuidance: true}, phase6Setup: null, advancedControls: [
    {key: 'argument_mapping', label: 'Arguments', effect: 'x', active: false, requiresInitialization: false, initialized: true},
  ]},
  schedule: {canSchedule: false, scheduledAt: null, targetKey: null, targetLabel: null, frozen: false},
  publicationReadiness: {windowOpen: false, earlyClose: null, preconditions: []},
  statistics: {upstreamUnavailable: false, groups: [{key: 'submission', label: 'Explore', tiles: []}],
    informedVoting: {participants: 9, statementCount: 4, excludedStatementCount: 0, excludedParticipantCount: 0,
      // An open process: the statement is named, its exact shift is withheld.
      largestShift: {text: 'Regional communities should share infrastructure funding.', shift: null}}},
  counts: {participants: 12, openFlags: 1, featuredStatements: 4},
  capabilities: {advancePhase: true, pause: true, publish: false, endParticipation: false, editSettings: true, useAdvancedPhases: true, initializePhase6: false, archive: true, previewReport: true},
  links: {self: '/api/v1/admin/conversations/7', participantView: '/c/community-strategy', moderation: '/admin/conversations/7/flags', statements: '/admin/conversations/7/statements', settings: '/admin/conversations/7/settings', termination: '/admin/conversations/7/termination'},
};

/** Closed and published, with the identity-reveal window open -- the danger-zone
 *  description, which is assembled from two parameterised sentences. */
const closedLifecycle: Lifecycle = {
  ...lifecycle,
  conversation: {...lifecycle.conversation, status: 'closed', publication: 'published', closedAt: '2026-07-01T12:00:00Z',
    identityReveal: {state: 'open', opensAt: '2026-07-01T12:00:00Z', closesAt: '2026-09-01T12:00:00Z', daysLeft: 30}},
  phase: {...lifecycle.phase, currentIndex: 2, activeKeys: ['public_results'], transition: null,
    steps: lifecycle.phase.steps.map((step, index) => ({...step, state: index === 2 ? 'current' : 'completed'}))},
};

/** The page takes the conversation id as a prop, so this renders the console itself
 *  rather than booting the whole app through a route -- which destabilises the
 *  neighbouring admin tests. Only the session, the catalogue and the admin payloads load. */
function renderConsole(locale = 'en') {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale={locale}><AdminLifecyclePage conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function serve(payload: Lifecycle, onRead?: () => void) {
  server.use(http.get(LIFECYCLE_URL, () => {
    onRead?.();
    return HttpResponse.json({data: payload});
  }));
}

test('the largest shift is named without its size before the final report, and with it after', async () => {
  serve(lifecycle);
  const open = renderConsole();
  expect(await screen.findByText(/Regional communities should share infrastructure funding\./, {}, {timeout: 10_000})).toBeVisible();
  expect(open.container.querySelector('.p6-shift')).toBeNull();
  open.unmount();

  const informedVoting = {...lifecycle.statistics.informedVoting!, largestShift: {text: 'Regional communities should share infrastructure funding.', shift: 12}};
  serve({...closedLifecycle, statistics: {...closedLifecycle.statistics, informedVoting}});
  const closed = renderConsole();
  expect(await screen.findByText(/Regional communities should share infrastructure funding\./, {}, {timeout: 10_000})).toBeVisible();
  expect(closed.container.querySelector('.p6-shift')).toHaveTextContent('12');
});

test('the page renders the console shell, not the legacy header and role bar', async () => {
  serve(lifecycle);
  const {container} = renderConsole();

  // The frame is the shell's: the sidebar landmark, the top bar and the main region all
  // come from AdminShell, so the page itself contributes only the content.
  expect(await screen.findByRole('navigation', {name: 'Admin sections'})).toBeVisible();
  expect(container.querySelector('.admin-shell')).not.toBeNull();
  expect(container.querySelectorAll('main')).toHaveLength(1);

  // The two things this issue removes, by the marks they left in the document: the legacy
  // shell's header, crumb, main and toast container, and the role bar. (The import itself
  // is a property of the diff, which the reviewer reads; its consequence is what a test
  // can see -- a class of LegacyShell on the page means the header is still in the tree.)
  for (const mark of ['.site-header', '.header-crumb', '.legacy-main', '#toast-container', '.role-bar']) {
    expect(container.querySelector(mark)).toBeNull();
  }
});

test('renders the admin console from the catalogue English', async () => {
  serve(lifecycle);
  renderConsole();

  expect(await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000})).toBeVisible();
  expect(screen.getByRole('list', {name: 'Consultation phase progress'})).toBeVisible();
  expect(screen.getByText('You are in phase 2 of 3')).toBeVisible();
  expect(screen.getByRole('group', {name: 'Phase control mode'})).toBeVisible();
  expect(screen.getByText('One check still needs attention before you can move on to Arguments.')).toBeVisible();
  expect(screen.getByRole('button', {name: 'Move on to Arguments →'})).toBeDisabled();
  expect(screen.getByText('12 participants joined', {exact: false})).toBeVisible();
  expect(screen.queryByRole('button', {name: 'Archive consultation'})).not.toBeInTheDocument();
  expect(screen.getByText('If you need time to invite participants back, a site admin can pause the consultation first.')).toBeVisible();
  // Inline markup in a catalogue message stays markup rather than being escaped into text.
  expect(within(screen.getByText(/You can open several phases/)).getByText('Advanced controls bypass readiness checks.').tagName).toBe('STRONG');
  // The document title is an interface frame around an untranslated content value.
  expect(document.title).toBe('Manage Community strategy — Proto');
  // Participant- and organizer-authored content is never routed through the catalogue.
  expect(screen.getByText('Regional communities should share infrastructure funding.', {exact: false})).toBeVisible();
  expect(screen.getByText('Every statement has been moderated', {exact: false})).toBeVisible();
});

test('phase effects and readiness checks use the catalogue for known identifiers', async () => {
  serve({...lifecycle, phase: {...lifecycle.phase, transition: {...lifecycle.phase.transition!,
    preconditions: [{id: 'all_featured', label: 'SERVER CHECK', met: true, note: null}],
  }}});
  renderConsole('qqx');
  expect(await screen.findByRole('checkbox', {name: /precond-all_featured/})).toBeVisible();
  expect(screen.getAllByText('(adminconv-effect-submission)')).toHaveLength(2);
  expect(screen.getByText('(adminconv-effect-argument_mapping)')).toBeVisible();
  expect(screen.queryByText('SERVER CHECK')).toBeNull();
});

test('edits no setting itself: Settings is reached from the sidebar', async () => {
  // The owner's condition: one setting, one place that edits it. The console used to carry
  // a second copy of the settings form -- title, intro, outro, the eligibility pair and the
  // complexity tier -- writing the same two endpoints the settings page writes. The
  // settings page is reached from the console sidebar, as every section is.
  serve(lifecycle);
  renderConsole();

  const sidebar = await screen.findByRole('navigation', {name: 'Admin sections'}, {timeout: 10_000});
  expect(within(sidebar).getByRole('link', {name: 'Settings'}))
    .toHaveAttribute('href', '/admin/conversations/7/settings');

  // Nothing on this page writes a setting any more. Queried by accessible name, so a
  // control that merely moved elsewhere on the page would still fail this.
  for (const name of ['Title', 'Introduction (Markdown, optional)', 'Closing text (Markdown, optional)',
    'Eligibility policy', 'Eligibility label']) {
    expect(screen.queryByLabelText(name)).toBeNull();
  }
  expect(screen.queryByRole('combobox', {name: 'Complexity tier'})).toBeNull();
  expect(screen.queryByRole('button', {name: /^Save( settings)?$/})).toBeNull();
  expect(screen.queryByRole('button', {name: 'Save recommendations'})).toBeNull();

  // What stays is what the settings page does not show, plus the tier as a fact.
  expect(screen.getByText(/Route \(locked after launch\)/)).toBeVisible();
  expect(screen.getByText(/Polis ID/)).toBeVisible();
  expect(screen.getByText(/Complexity tier/)).toBeVisible();
});

const moderatorLifecycle: Lifecycle = {
  ...lifecycle,
  operator: {roleLabel: 'Moderator'},
  phase: {...lifecycle.phase, activeKeys: ['submission', 'informed_voting']},
  schedule: {canSchedule: true, scheduledAt: '2026-11-01T12:00:00Z', targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false},
  capabilities: {advancePhase: false, pause: false, publish: false, endParticipation: false, editSettings: false, useAdvancedPhases: false, initializePhase6: false, archive: false, previewReport: false},
};

test('organizers see return rates, with bands while live and exact counts after publication', async () => {
  const row: components['schemas']['AdminPhaseReturn'] = {
    phase: 'argument_mapping', percentage: {lower: 40, upper: 50}, scheduled: true,
    returned: null, explore: null, medianMinutes: 1550,
  };
  serve({...lifecycle, statistics: {...lifecycle.statistics, returns: [row]}});
  const open = renderConsole();
  const name = testMessages['adminconv-returns-heading']!;
  const live = within(await screen.findByRole('region', {name}));
  expect(live.getByText('40% to 50%')).toBeVisible();
  expect(live.getByText('Scheduled opening')).toBeVisible();
  expect(live.getByText(/1 d 1 h 50 min/)).toBeVisible();
  expect(live.queryByText(/of 40 Explore respondents/)).toBeNull();
  open.unmount();

  serve({...closedLifecycle, statistics: {...closedLifecycle.statistics, returns: [
    {...row, phase: 'informed_voting', percentage: 45, returned: 18, explore: 40, scheduled: null, medianMinutes: null},
  ]}});
  renderConsole();
  const closed = within(await screen.findByRole('region', {name}));
  expect(closed.getByText('45%')).toBeVisible();
  expect(closed.getByText('18 of 40 Explore respondents')).toBeVisible();
  expect(closed.queryByText(/Median time|Manual opening|Scheduled opening/)).toBeNull();
});

test('the moderator view has no return statistics', async () => {
  serve({...moderatorLifecycle, statistics: {...moderatorLifecycle.statistics, returns: [
    {phase: 'argument_mapping', percentage: 25, returned: 10, explore: 40, scheduled: false, medianMinutes: 2},
  ]}});
  renderConsole();
  await screen.findByRole('heading', {name: 'Community strategy'});
  expect(screen.queryByRole('region', {name: testMessages['adminconv-returns-heading']!})).toBeNull();
});

test.each([
  ['an organizer or site admin', () => lifecycle],
  ['a moderator', () => moderatorLifecycle],
] as const)('the Overview has no Content & access block for %s; the sidebar reaches every section', async (_role, payload) => {
  // Owner, 2026-10-09: the block only repeated the sidebar and the section tab strips, and
  // once Invitations is always in the Settings strip nothing is reachable from it alone.
  serve(payload());
  renderConsole();

  const sidebar = await screen.findByRole('navigation', {name: 'Admin sections'}, {timeout: 10_000});
  expect(screen.queryByText('Content & access')).toBeNull();
  expect(document.querySelector('.manage-grid, .manage-card')).toBeNull();
  // The page's own content links to none of the pages the block's cards opened.
  const main = screen.getByRole('main');
  for (const old of ['statements', 'invites', 'featured', 'participants', 'flags', 'roles', 'settings']) {
    expect(main.querySelector(`a[href="/admin/conversations/7/${old}"]`)).toBeNull();
  }
  // Every section is one click away in the sidebar, for every role.
  expect(within(sidebar).getByRole('link', {name: 'Overview'})).toHaveAttribute('href', '/admin/conversations/7');
  expect(within(sidebar).getByRole('link', {name: 'Settings'})).toHaveAttribute('href', '/admin/conversations/7/settings');
  expect(within(sidebar).getByRole('link', {name: /^Moderation/})).toHaveAttribute('href', '/admin/conversations/7/flags');
  expect(within(sidebar).getByRole('link', {name: 'Content'})).toHaveAttribute('href', '/admin/conversations/7/statements');
});

/** The lifecycle with a public-results toggle that is on: archiving leaves it on (#258). */
const withPublicResults: Lifecycle = {...lifecycle, phase: {...lifecycle.phase, advancedControls: [
  ...lifecycle.phase.advancedControls,
  {key: 'public_results', label: 'Report', effect: 'x', active: true, requiresInitialization: false, initialized: true},
]}};

test('deleting an empty consultation goes to the site admin dashboard, which says so', async () => {
  let deletions = 0;
  server.use(
    http.get(TERMINATION_URL, () => HttpResponse.json({data: {
      conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
      deletion: {state: 'eligible', validVoteCount: 0, reason: 'No valid votes.'},
      links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
    }})),
    http.delete(LIFECYCLE_URL, () => {
      deletions += 1;
      return HttpResponse.json({data: {deleted: true, conversationId: 7, links: {admin: '/site-admin'}}});
    }),
  );
  serve(lifecycle);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter initialEntries={['/admin/conversations/7']}>
          <Suspense fallback={null}>
            <MessageProvider locale="en">
              <Routes>
                <Route path="/admin/conversations/7" element={<AdminLifecyclePage conversationId={7} csrfToken="test-csrf-token" />} />
                <Route path="/site-admin" element={<AdminCatalogPage csrfToken="test-csrf-token" />} />
              </Routes>
            </MessageProvider>
          </Suspense>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole('button', {name: 'Delete consultation'}, {timeout: 10_000}));

    expect(await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1})).toBeVisible();
    expect(screen.getAllByText('“Community strategy” was deleted.')[0]).toBeVisible();
    expect(deletions).toBe(1);
  } finally {
    confirmation.mockRestore();
  }
});

test('does not recommend archiving a published consultation with votes', async () => {
  server.use(http.get(TERMINATION_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    deletion: {state: 'blocked_by_votes', validVoteCount: 3, reason: 'Conversations with votes are retained; archive it instead.'},
    links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
  }})));
  serve({...closedLifecycle, capabilities: {...closedLifecycle.capabilities, archive: false}});
  renderConsole();

  await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
  expect(screen.queryByRole('button', {name: 'Archive consultation'})).toBeNull();
  expect(screen.queryByRole('button', {name: 'Reopen consultation'})).toBeNull();
});

test('offers archive for a voted consultation and lets the admin reopen it', async () => {
  const requestedStates: boolean[] = [];
  let csrfHeader: string | null = null;
  server.use(
    http.get(TERMINATION_URL, () => HttpResponse.json({data: {
      conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
      deletion: {state: 'blocked_by_votes', validVoteCount: 3, reason: 'Conversations with votes are retained; archive it instead.'},
      links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
    }})),
    http.put(ARCHIVE_URL, async ({request}) => {
      const body = await request.json() as {archived: boolean};
      requestedStates.push(body.archived);
      csrfHeader = request.headers.get('X-CSRFToken');
      // Archiving changes the status only; public results stay on.
      const updatedLifecycle = {
        ...withPublicResults,
        conversation: {...lifecycle.conversation, status: body.archived ? 'archived' as const : 'active' as const},
      };
      return HttpResponse.json({data: {archived: body.archived, changed: true, lifecycle: updatedLifecycle}});
    }),
  );
  serve(withPublicResults);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);

  try {
    const {container} = renderConsole();
    await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
    const publicResults = () => container.querySelectorAll<HTMLInputElement>('.phases-form input[type="checkbox"]')[1]!;
    expect(publicResults().checked).toBe(true);

    const archive = screen.getByRole('button', {name: 'Archive consultation'});
    // The button is described by the row that says what archiving does.
    expect(document.getElementById(archive.getAttribute('aria-describedby')!)).toHaveClass('danger-row-desc');
    archive.click();
    expect(confirmation).toHaveBeenCalledTimes(1);

    expect(await screen.findByRole('button', {name: 'Reopen consultation'})).toBeVisible();
    expect(container.querySelector('.status-pill--closed')).not.toBeNull();
    expect(requestedStates).toEqual([true]);
    expect(csrfHeader).toBe('test-csrf-token');
    // The checkboxes follow the server: public results are still on.
    expect(publicResults().checked).toBe(true);
    // An archived consultation offers no Publish row: it goes back by Reopen.
    expect(screen.queryByRole('button', {name: /publish/i})).toBeNull();

    screen.getByRole('button', {name: 'Reopen consultation'}).click();
    expect(await screen.findByRole('button', {name: 'Archive consultation'})).toBeVisible();
    expect(requestedStates).toEqual([true, false]);
    expect(confirmation).toHaveBeenCalledTimes(2);
  } finally {
    confirmation.mockRestore();
  }
});

test('does not send an archive request when the admin cancels confirmation', async () => {
  const requestedStates: boolean[] = [];
  server.use(
    http.get(TERMINATION_URL, () => HttpResponse.json({data: {
      conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
      deletion: {state: 'blocked_by_votes', validVoteCount: 3, reason: 'Conversations with votes are retained; archive it instead.'},
      links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
    }})),
    http.put(ARCHIVE_URL, async ({request}) => {
      const body = await request.json() as {archived: boolean};
      requestedStates.push(body.archived);
      return HttpResponse.json({data: {archived: body.archived, changed: true, lifecycle}});
    }),
  );
  serve(lifecycle);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);

  try {
    renderConsole();
    await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
    screen.getByRole('button', {name: 'Archive consultation'}).click();
    expect(confirmation).toHaveBeenCalledTimes(1);
    expect(requestedStates).toEqual([]);
  } finally {
    confirmation.mockRestore();
  }
});

test('a refused archive leaves the consultation as it was and reads the server again', async () => {
  let lifecycleReads = 0;
  server.use(
    http.get(TERMINATION_URL, () => HttpResponse.json({data: {
      conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
      deletion: {state: 'blocked_by_votes', validVoteCount: 3, reason: 'Conversations with votes are retained; archive it instead.'},
      links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
    }})),
    http.put(ARCHIVE_URL, () => HttpResponse.json(
      {error: {code: 'conversation_closed', message: 'SERVER message.'}}, {status: 409})),
  );
  serve(lifecycle, () => { lifecycleReads += 1; });
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);

  try {
    const {container} = renderConsole();
    await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
    const readsBefore = lifecycleReads;
    screen.getByRole('button', {name: 'Archive consultation'}).click();

    await waitFor(() => expect(lifecycleReads).toBeGreaterThan(readsBefore));
    expect(container.querySelector('.status-pill--closed')).toBeNull();
    expect(screen.getByRole('button', {name: 'Archive consultation'})).toBeVisible();
  } finally {
    confirmation.mockRestore();
  }
});

test('does not offer archive when the lifecycle capability is false', async () => {
  server.use(http.get(TERMINATION_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    deletion: {state: 'blocked_by_votes', validVoteCount: 3, reason: 'Conversations with votes are retained; archive it instead.'},
    links: {self: TERMINATION_URL, lifecycle: '/admin/conversations/7'},
  }})));
  serve({...lifecycle, capabilities: {...lifecycle.capabilities, archive: false}});
  renderConsole();

  await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
  expect(screen.queryByRole('button', {name: 'Archive consultation'})).not.toBeInTheDocument();
});

test('a moderator sees the phase control and statistics read-only, with nothing that changes a phase', async () => {
  // Owner, 2026-10-09: moderators see the Overview, phase control and statistics included,
  // but cannot change anything there. Read-only means text, not disabled controls.
  serve(moderatorLifecycle);
  const {container} = renderConsole();

  expect(await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000})).toBeVisible();
  expect(screen.getByText('You are in phase 2 of 3')).toBeVisible();
  expect(screen.getByText('Regional communities should share infrastructure funding.', {exact: false})).toBeVisible();
  expect(screen.getByText('Only an organizer or site admin can change phases.')).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Participation over time'})).not.toBeInTheDocument();

  for (const name of [/Move on/, /^Pause$/, /^Resume$/, /^Save phases$/, /^Initialise Phase 6$/, /^Set$/, /^Edit$/, /^Freeze$/, /^Advanced$/]) {
    expect(screen.queryByRole('button', {name})).toBeNull();
  }
  expect(screen.queryByRole('group', {name: 'Phase control mode'})).toBeNull();
  // Nothing operable anywhere in the phase control: no button, no checkbox, no date input.
  expect(container.querySelectorAll(
    '#phaseControl :is(button, input, select, form), .mode-guided-part :is(button, input, select, form), .mode-advanced-part',
  )).toHaveLength(0);
});

test('a moderator is told which phase comes next and when, only while a transition is scheduled', async () => {
  // Owner, 2026-10-09: for a moderator no readiness list and no "next phase" head; one plain
  // line when a transition is scheduled, in the participant notice's words.
  serve(moderatorLifecycle);
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const line = container.querySelector('.admin-scheduled-transition');
  expect(line).not.toBeNull();
  const [before] = testMessages['conv-scheduled-transition']!.split('<strong>');
  expect(line!.textContent!.startsWith(before!)).toBe(true);
  expect(line!.querySelector('strong')).toHaveTextContent(testMessages['phase-label-argument_mapping']!);
  expect(line!.querySelector('time')).toHaveAttribute('datetime', '2026-11-01T12:00:00Z');
  // Text only, and no readiness list.
  expect(line!.querySelectorAll('button, input, a')).toHaveLength(0);
  expect(screen.queryByText('Every statement has been moderated', {exact: false})).toBeNull();
});

test('a moderator sees no next-phase line when nothing is scheduled, or the schedule is frozen', async () => {
  for (const schedule of [
    {...moderatorLifecycle.schedule, scheduledAt: null, targetKey: null, targetLabel: null},
    {...moderatorLifecycle.schedule, frozen: true},
  ]) {
    serve({...moderatorLifecycle, schedule});
    const {container, unmount} = renderConsole();

    await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
    expect(container.querySelector('.admin-scheduled-transition')).toBeNull();
    unmount();
  }
});

test('an organizer who is not a site admin is offered the schedule, as they are Move on (#305)', async () => {
  serve({
    ...lifecycle,
    operator: {roleLabel: 'Organizer'},
    schedule: {canSchedule: true, scheduledAt: null, targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false},
    capabilities: {...lifecycle.capabilities, pause: false, useAdvancedPhases: false, archive: false, previewReport: false},
  });
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  expect(container.querySelector('.schedule-card input#scheduled-at')).not.toBeNull();
});

test.each([
  ['a cancel that found no schedule left says so', false, true],
  ['a cancel that cleared the schedule adds no note', true, false],
] as const)('%s (#344)', async (_name, changed, noted) => {
  const scheduled: Lifecycle = {...lifecycle, schedule: {canSchedule: true, scheduledAt: '2026-11-01T12:00:00Z', targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false}};
  const cleared: Lifecycle = {...lifecycle, schedule: {...scheduled.schedule, scheduledAt: null}};
  let cancelled = false;
  server.use(http.put(SCHEDULE_URL, () => {
    cancelled = true;
    return HttpResponse.json({data: {changed, lifecycle: cleared}});
  }));
  serve(scheduled);
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  within(container.querySelector<HTMLElement>('.schedule-card')!).getByRole('button', {name: testMessages['common-cancel']!}).click();
  await screen.findByText(testMessages['adminconv-no-schedule']!);
  expect(cancelled).toBe(true);
  const note = testMessages['adminconv-schedule-nothing-to-cancel']!;
  // Shown on the page...
  const visible = [...container.querySelectorAll('.mode-guided-part p')].some((element) => element.textContent === note);
  expect(visible).toBe(noted);
  // ...and, separately, read out through the console's polite live region.
  const polite = container.querySelector('.admin-shell__announcer[aria-live="polite"]');
  expect(polite).not.toBeNull();
  if (noted) await waitFor(() => expect(polite).toHaveTextContent(note));
  else expect(polite!.textContent).not.toContain(note);
});

test('a double click on Cancel sends one cancel and adds no nothing-to-cancel note', async () => {
  const scheduled: Lifecycle = {...lifecycle, schedule: {canSchedule: true, scheduledAt: '2026-11-01T12:00:00Z', targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false}};
  const cleared: Lifecycle = {...lifecycle, schedule: {...scheduled.schedule, scheduledAt: null}};
  let puts = 0;
  server.use(http.put(SCHEDULE_URL, async () => {
    puts += 1;
    // The first cancel clears the schedule; a second one would find nothing left.
    const changed = puts === 1;
    await new Promise((resolve) => setTimeout(resolve, 50));
    return HttpResponse.json({data: {changed, lifecycle: cleared}});
  }));
  serve(scheduled);
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const cancel = within(container.querySelector<HTMLElement>('.schedule-card')!).getByRole('button', {name: testMessages['common-cancel']!});
  cancel.click();
  await waitFor(() => expect(cancel).toBeDisabled());
  cancel.click();
  await screen.findByText(testMessages['adminconv-no-schedule']!);
  expect(puts).toBe(1);
  expect(screen.queryAllByText(testMessages['adminconv-schedule-nothing-to-cancel']!)).toHaveLength(0);
});

test('a second click 100 ms after Cancel lands on Set and sends nothing: the date was emptied', async () => {
  // Once Freeze and Cancel go, Set sits where Cancel was. A second click there must not
  // send the old date back and bring the schedule back.
  const scheduled: Lifecycle = {...lifecycle, schedule: {canSchedule: true, scheduledAt: '2026-11-01T12:00:00Z', targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false}};
  const cleared: Lifecycle = {...lifecycle, schedule: {...scheduled.schedule, scheduledAt: null}};
  const bodies: unknown[] = [];
  server.use(http.put(SCHEDULE_URL, async ({request}) => {
    const body = await request.json() as {scheduledAt: string | null};
    bodies.push(body);
    return HttpResponse.json({data: {changed: true, lifecycle: body.scheduledAt === null ? cleared : scheduled}});
  }));
  serve(scheduled);
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const card = container.querySelector<HTMLElement>('.schedule-card')!;
  within(card).getByRole('button', {name: testMessages['common-cancel']!}).click();
  await new Promise((resolve) => setTimeout(resolve, 100));
  const set = within(card).getByRole('button', {name: testMessages['adminconv-set']!});
  set.click();
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(bodies).toEqual([{scheduledAt: null, frozen: false}]);
  expect(set).toBeDisabled();
  expect(within(card).getByText(testMessages['adminconv-no-schedule']!)).toBeVisible();
});

test('Set is disabled while the date is empty', async () => {
  serve({...lifecycle, schedule: {canSchedule: true, scheduledAt: null, targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false}});
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const card = container.querySelector<HTMLElement>('.schedule-card')!;
  const set = within(card).getByRole('button', {name: testMessages['adminconv-set']!});
  expect(set).toBeEnabled();
  fireEvent.change(container.querySelector<HTMLInputElement>('#scheduled-at')!, {target: {value: ''}});
  expect(set).toBeDisabled();
});

test('a refused schedule write re-reads the lifecycle, so the card does not stay stale', async () => {
  const scheduled: Lifecycle = {...lifecycle, schedule: {canSchedule: true, scheduledAt: '2026-11-01T12:00:00Z', targetKey: 'argument_mapping', targetLabel: 'Arguments', frozen: false}};
  let reads = 0;
  server.use(http.put(SCHEDULE_URL, () => HttpResponse.json(
    {error: {code: 'schedule_unavailable', message: 'Only an active-to-passive next phase can be scheduled.'}}, {status: 409},
  )));
  serve(scheduled, () => {reads += 1;});
  const {container} = renderConsole();

  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const before = reads;
  within(container.querySelector<HTMLElement>('.schedule-card')!).getByRole('button', {name: testMessages['adminconv-freeze']!}).click();
  await waitFor(() => expect(reads).toBeGreaterThan(before));
});

const startsWith = (text: string) => new RegExp(`^${text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`);
const PRELIMINARY_LINK = startsWith(testMessages['adminconv-preview-report-preliminary']!);
const FINAL_LINK = startsWith(testMessages['adminconv-preview-report-final']!);

test('a site admin can preview the report from the Publish report row while it is unpublished', async () => {
  serve(lifecycle);
  renderConsole();

  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview');
  expect(link.closest('.danger-row-title')).toHaveTextContent(testMessages['adminconv-publish-report']!);
});

test.each([
  ['without the capability (moderators)', {...lifecycle, capabilities: {...lifecycle.capabilities, previewReport: false}}],
  ['once the report is published', {...closedLifecycle, capabilities: {...closedLifecycle.capabilities, previewReport: false}}],
] as const)('no preview link %s', async (_case, payload) => {
  serve(payload);
  renderConsole();

  expect(await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000})).toBeVisible();
  expect(screen.queryByRole('link', {name: PRELIMINARY_LINK})).toBeNull();
});

test.each([
  ['a site admin', () => lifecycle, true],
  ['an organizer', () => ({...lifecycle, operator: {roleLabel: 'Organizer'},
    capabilities: {...lifecycle.capabilities, useAdvancedPhases: false, archive: false, previewReport: false}}), false],
  ['a moderator', () => moderatorLifecycle, false],
] as const)('the staff reminder dry run (#576) is shown only to site admins: %s', async (_role, payload, shown) => {
  serve(payload());
  renderConsole();
  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  expect(screen.queryByText('Reminders to staff') !== null).toBe(shown);
});

/** Featured selection on the full route, where the shorter route (#738) is offered: End participation takes it (#770). */
const earlyLifecycle: Lifecycle = {
  ...lifecycle,
  publicationReadiness: {windowOpen: false, preconditions: [{id: 'cleanup_reviewed_results', label: 'Reviewed preliminary results', met: null, note: null}],
    earlyClose: {route: 'short_results', skippedPhases: [{key: 'argument_mapping', label: 'Arguments'}, {key: 'informed_voting', label: 'Informed vote'}]}},
  // As the server sends it: End participation here, Publish only in the Report window.
  capabilities: {...lifecycle.capabilities, publish: false, endParticipation: true},
};

/** The Report phase with its window open, where Publish is offered (#770: only here). */
const reportLifecycle: Lifecycle = {
  ...earlyLifecycle,
  phase: {...lifecycle.phase, currentIndex: 2, activeKeys: ['public_results'], transition: null},
  publicationReadiness: {...earlyLifecycle.publicationReadiness, windowOpen: true, earlyClose: null},
  capabilities: {...lifecycle.capabilities, publish: true, endParticipation: false},
};

test('Publish is offered only in the Report window; before it, End participation takes the shorter route (#770)', async () => {
  // Owner, 2026-12-24 (Q2): every route is end participation -> review in Report -> publish.
  serve(earlyLifecycle);
  const {container} = renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview?route=short_results');
  expect(container.querySelector('.cleanup-publish-form')).toBeNull();
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeDisabled();
  expect(screen.getByRole('button', {name: testMessages['adminconv-end-participation']!})).toBeEnabled();
});

test('Publish in the Report window sends the ticked points and the phase the page shows, no route (#762)', async () => {
  const bodies: unknown[] = [];
  server.use(http.post(new URL('/api/v1/admin/conversations/7/publication', globalThis.location.origin).toString(), async ({request}) => {
    bodies.push(await request.json());
    return HttpResponse.json({data: {lifecycle: closedLifecycle}}, {status: 201});
  }));
  serve(reportLifecycle);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    const {container} = renderConsole();
    const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
    const row = link.closest<HTMLElement>('.danger-row')!;
    fireEvent.click(within(row).getByRole('checkbox'));
    fireEvent.click(within(row).getByRole('button', {name: testMessages['adminconv-publish-report']!}));
    await waitFor(() => expect(bodies).toEqual([{confirmedPreconditionIds: ['cleanup_reviewed_results'], sourcePhase: 'public_results'}]));
    expect(confirmation).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(container.querySelector('.cleanup-publish-form')).toBeNull());
  } finally {
    confirmation.mockRestore();
  }
});

test('Publish on a page whose phase has moved says so and re-reads the lifecycle (#762)', async () => {
  let reads = 0;
  server.use(http.post(new URL('/api/v1/admin/conversations/7/publication', globalThis.location.origin).toString(), () =>
    HttpResponse.json({error: {code: 'transition_conflict', message: 'server text'}}, {status: 409})));
  serve(reportLifecycle, () => {reads += 1;});
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    renderConsole();
    const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
    const row = link.closest<HTMLElement>('.danger-row')!;
    fireEvent.click(within(row).getByRole('checkbox'));
    const readsBefore = reads;
    fireEvent.click(within(row).getByRole('button', {name: testMessages['adminconv-publish-report']!}));
    expect(await screen.findByText(testMessages['adminconv-phase-already-moved']!)).toBeVisible();
    await waitFor(() => expect(reads).toBeGreaterThan(readsBefore));
    expect(screen.queryByText('server text')).toBeNull();
  } finally {
    confirmation.mockRestore();
  }
});

test('the final report preview link is offered where Publish is: in the Report window, not before it', async () => {
  // Owner, Q60 (#738): two links, the preliminary report and the report as Publish would publish it.
  serve(reportLifecycle);
  const {unmount} = renderConsole();
  const link = await screen.findByRole('link', {name: FINAL_LINK}, {timeout: 10_000});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview?mode=final');
  expect(screen.getByRole('link', {name: PRELIMINARY_LINK})).toHaveAttribute('href', '/admin/conversations/7/report-preview');
  unmount();
  serve(earlyLifecycle);
  renderConsole();
  await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(screen.queryByRole('link', {name: FINAL_LINK})).toBeNull();
});

test('a readiness point not yet done links to where it is done; a done point is plain text', async () => {
  // Owner, 2026-12-20 (#738). Each point shows its catalogue message, looked up by the
  // point's id, never the server's English label.
  const point = (key: string) => testMessages[key]!;
  serve({...reportLifecycle, publicationReadiness: {...reportLifecycle.publicationReadiness, preconditions: [
    {id: 'cleanup_reviewed_results', label: 'POINT RESULTS', met: null, note: null},
    {id: 'cleanup_moderated_flagged', label: 'POINT FLAGS', met: null, note: null},
    {id: 'cleanup_reviewed_exclusions', label: 'POINT PEOPLE', met: null, note: null},
    {id: 'cleanup_report_intro', label: 'POINT INTRO', met: null, note: null},
    {id: 'phase6_initialized', label: 'POINT INIT', met: true, note: null},
  ]}});
  renderConsole();
  const flags = await screen.findByRole('link', {name: point('adminconv-cleanup-li2')}, {timeout: 10_000});
  expect(flags).toHaveAttribute('href', '/admin/conversations/7/moderation/flags');
  expect(screen.getByRole('link', {name: point('adminconv-cleanup-li1')})).toHaveAttribute('href', '/admin/conversations/7/report-preview');
  expect(screen.getByRole('link', {name: point('adminconv-cleanup-li3')})).toHaveAttribute('href', '/admin/conversations/7/moderation/people');
  expect(screen.getByText(point('adminconv-cleanup-li4'))).toBeVisible();
  expect(screen.queryByRole('link', {name: point('adminconv-cleanup-li4')})).toBeNull();
  expect(screen.getByText(point('adminconv-cleanup-p6'))).toBeVisible();
  expect(screen.queryByText(/POINT /)).toBeNull();
  // Ticking a point marks it done: its link goes.
  fireEvent.click(screen.getByRole('checkbox', {name: point('adminconv-cleanup-li2')}));
  expect(screen.queryByRole('link', {name: point('adminconv-cleanup-li2')})).toBeNull();
});

test('an organizer sees Ending the consultation with publishing and the preview, but not delete or archive', async () => {
  // Owner, 2026-12-20: organizers may publish the report and preview it; deleting,
  // archiving and reopening stay with site admins.
  let terminationReads = 0;
  server.use(http.get(TERMINATION_URL, () => {terminationReads += 1; return HttpResponse.json({}, {status: 403});}));
  serve({...reportLifecycle, operator: {roleLabel: 'Organizer'},
    capabilities: {...reportLifecycle.capabilities, pause: false, useAdvancedPhases: false, archive: false}});
  renderConsole();

  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview');
  expect(screen.getByText(testMessages['adminconv-danger-label']!)).toBeVisible();
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeEnabled();
  expect(screen.queryByText(testMessages['adminconv-delete-title']!)).toBeNull();
  expect(screen.queryByText(testMessages['adminconv-archive-title']!)).toBeNull();
  expect(terminationReads).toBe(0);
});

test('a moderator has no Ending the consultation section', async () => {
  serve(moderatorLifecycle);
  renderConsole();
  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  expect(screen.queryByText(testMessages['adminconv-danger-label']!)).toBeNull();
  expect(screen.queryByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeNull();
});

test('without the publish capability the Publish report row offers no form, even with an early route', async () => {
  // The server computes capabilities.publish (false outside the Report window); the page follows it.
  serve(earlyLifecycle);
  const {container} = renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(container.querySelector('.cleanup-publish-form')).toBeNull();
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeDisabled();
});

test('without an early route the Publish report row stays unavailable before the Report phase', async () => {
  serve(lifecycle);
  renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview');
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeDisabled();
  expect(screen.queryByRole('link', {name: FINAL_LINK})).toBeNull();
});

test('the Explore schedule lets organizers opt in to an early closure and keeps it when frozen', async () => {
  serve({...lifecycle, schedule: {...lifecycle.schedule, canSchedule: true}});
  const writes: unknown[] = [];
  server.use(http.put(SCHEDULE_URL, async ({request}) => {
    const body = await request.json() as components['schemas']['AdminScheduleRequest'];
    writes.push(body);
    return HttpResponse.json({data: {changed: true, lifecycle: {
      ...lifecycle, schedule: {...lifecycle.schedule, canSchedule: true, ...body},
    }}});
  }));
  const {container} = renderConsole();
  const option = await screen.findByRole('checkbox', {
    name: testMessages['adminconv-schedule-close-statements']!,
  });
  const card = within(container.querySelector<HTMLElement>('.schedule-card')!);
  expect(option).not.toBeChecked();
  fireEvent.change(card.getByLabelText(testMessages['adminconv-scheduled-aria']!), {target: {value: '2030-01-03T11:00'}});
  fireEvent.click(option);
  fireEvent.click(card.getByRole('button', {name: testMessages['adminconv-set']!}));
  const freeze = await card.findByRole('button', {name: testMessages['adminconv-freeze']!});
  expect(option).toBeChecked();
  fireEvent.click(freeze);
  await card.findByRole('button', {name: testMessages['adminconv-unfreeze']!});
  expect(writes).toEqual([
    {scheduledAt: '2030-01-03T11:00:00.000Z', frozen: false, closeStatementsEarly: true},
    {scheduledAt: '2030-01-03T11:00:00.000Z', frozen: true, closeStatementsEarly: true},
  ]);
  expect(option).toBeChecked();
});

test('scheduling the end of Arguments has no early statement closure option', async () => {
  serve({...lifecycle, phase: {...lifecycle.phase, transition: {
    ...lifecycle.phase.transition!, source: {key: 'argument_mapping', label: 'Arguments'},
  }}, schedule: {...lifecycle.schedule, canSchedule: true}});
  renderConsole();
  await screen.findByLabelText(testMessages['adminconv-scheduled-aria']!);
  expect(screen.queryByRole('checkbox', {name: testMessages['adminconv-schedule-close-statements']!})).toBeNull();
});

test.each([true, false])('the Move on preview is limited to site admins (site admin = %s)', async (siteAdmin) => {
  serve({...lifecycle, capabilities: {...lifecycle.capabilities, useAdvancedPhases: siteAdmin}});
  renderConsole();
  await screen.findByRole('list', {name: 'Consultation phase progress'}, {timeout: 10_000});
  const link = screen.queryByRole('link', {name: testMessages['adminconv-preview-move']!});
  if (siteAdmin) expect(link).toHaveAttribute('href', '/admin/conversations/7/report-preview?view=participant&mode=final');
  else expect(link).toBeNull();
});

const END_URL = new URL('/api/v1/admin/conversations/7/participation-end', globalThis.location.origin).toString();
const END_BUTTON = testMessages['adminconv-end-participation']!;

test('End participation takes the offered shorter route and sends the phase the page shows (#770)', async () => {
  const bodies: unknown[] = [];
  const inReport: Lifecycle = {...lifecycle, publicationReadiness: {windowOpen: true, earlyClose: null, preconditions: []}, capabilities: {...lifecycle.capabilities, publish: true}};
  server.use(http.post(END_URL, async ({request}) => {
    bodies.push(await request.json());
    return HttpResponse.json({data: {lifecycle: inReport}});
  }));
  serve(earlyLifecycle);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    renderConsole();
    fireEvent.click(await screen.findByRole('button', {name: END_BUTTON}, {timeout: 10_000}));
    await waitFor(() => expect(bodies).toEqual([{phaseRoute: 'short_results', sourcePhase: 'submission'}]));
    expect(confirmation).toHaveBeenCalledTimes(1);
    // In the Report window there is no shorter route left: the row goes, Publish stays.
    await waitFor(() => expect(screen.queryByRole('button', {name: END_BUTTON})).toBeNull());
  } finally {
    confirmation.mockRestore();
  }
});

test('End participation sends nothing when the confirmation is cancelled', async () => {
  let posts = 0;
  server.use(http.post(END_URL, () => {
    posts += 1;
    return HttpResponse.json({data: {lifecycle: earlyLifecycle}});
  }));
  serve(earlyLifecycle);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  try {
    renderConsole();
    fireEvent.click(await screen.findByRole('button', {name: END_BUTTON}, {timeout: 10_000}));
    expect(confirmation).toHaveBeenCalledTimes(1);
    expect(posts).toBe(0);
  } finally {
    confirmation.mockRestore();
  }
});

test('a page that is out of date reads the lifecycle again after End participation (#770)', async () => {
  let reads = 0;
  server.use(http.post(END_URL, () => HttpResponse.json({error: {
    code: 'transition_conflict', message: 'The conversation changed concurrently. Reload before retrying.',
  }}, {status: 409})));
  serve(earlyLifecycle, () => {reads += 1;});
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    renderConsole();
    fireEvent.click(await screen.findByRole('button', {name: END_BUTTON}, {timeout: 10_000}));
    expect(await screen.findByText(testMessages['adminconv-phase-already-moved']!)).toBeVisible();
    await waitFor(() => expect(reads).toBeGreaterThan(1));
  } finally {
    confirmation.mockRestore();
  }
});

test('End participation is offered only with an early route and the endParticipation capability', async () => {
  serve({...earlyLifecycle, capabilities: {...earlyLifecycle.capabilities, endParticipation: false}});
  renderConsole();
  await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(screen.queryByRole('button', {name: END_BUTTON})).toBeNull();
});

test('End participation without a confirmed featured statement shows the unmet point, linked to Featured, and is disabled', async () => {
  // The server refuses featured_unconfirmed and sets capabilities.endParticipation false (#738, #770).
  serve({...earlyLifecycle, capabilities: {...earlyLifecycle.capabilities, endParticipation: false},
    publicationReadiness: {...earlyLifecycle.publicationReadiness, preconditions: [{id: 'all_featured', label: 'POINT FEATURED', met: false, note: null}]}});
  renderConsole();
  const button = await screen.findByRole('button', {name: END_BUTTON}, {timeout: 10_000});
  expect(button).toBeDisabled();
  const row = button.closest<HTMLElement>('.danger-row')!;
  expect(within(row).getByRole('link', {name: testMessages['precond-all_featured']!})).toHaveAttribute('href', '/admin/conversations/7/moderation/featured');
});

test('before the Report phase End participation follows endParticipation, not publish', async () => {
  // A payload from before the separate capability: publish true, endParticipation false.
  serve({...earlyLifecycle, capabilities: {...earlyLifecycle.capabilities, publish: true, endParticipation: false}});
  const {container} = renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(screen.queryByRole('button', {name: END_BUTTON})).toBeNull();
  // Publish needs the Report window as well as the capability.
  expect(container.querySelector('.cleanup-publish-form')).toBeNull();
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByRole('button', {name: testMessages['adminconv-publish-report']!})).toBeDisabled();
});

test('each button follows its own capability: End participation in Featured selection, Publish in Report', async () => {
  serve(earlyLifecycle);
  const first = renderConsole();
  expect(await screen.findByRole('button', {name: END_BUTTON}, {timeout: 10_000})).toBeEnabled();
  expect(first.container.querySelector('.cleanup-publish-form')).toBeNull();
  first.unmount();

  serve(reportLifecycle);
  const second = renderConsole();
  await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(second.container.querySelector('.cleanup-publish-form')).not.toBeNull();
  expect(screen.queryByRole('button', {name: END_BUTTON})).toBeNull();
});

test('in the Report window without the publish capability there is no Publish form', async () => {
  serve({...reportLifecycle, capabilities: {...reportLifecycle.capabilities, publish: false}});
  const {container} = renderConsole();
  await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(container.querySelector('.cleanup-publish-form')).toBeNull();
});

test('a Report window without an informed voting round says why Publish is not offered (#770)', async () => {
  serve({...lifecycle, publicationReadiness: {windowOpen: true, earlyClose: null, preconditions: [
    {id: 'phase6_initialized', label: 'Informed voting round initialized', met: false, note: null},
  ]}});
  renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  expect(within(link.closest<HTMLElement>('.danger-row')!).getByText(testMessages['adminconv-report-no-informed-vote']!)).toBeVisible();
});

test('Report open together with a participation phase says why Publish is not offered (#770)', async () => {
  serve({...lifecycle, phase: {...lifecycle.phase, activeKeys: ['submission', 'public_results']},
    publicationReadiness: {windowOpen: false, earlyClose: null, preconditions: []}});
  renderConsole();
  const link = await screen.findByRole('link', {name: PRELIMINARY_LINK}, {timeout: 10_000});
  const row = within(link.closest<HTMLElement>('.danger-row')!);
  expect(row.getByText(testMessages['adminconv-publish-phases-open']!)).toBeVisible();
  expect(row.queryByText(testMessages['adminconv-publish-unavailable']!)).toBeNull();
});

test('the Advanced ticks follow the phases, and a save from older phases is refused', async () => {
  const at = (key: string): Lifecycle => ({...lifecycle, phase: {...lifecycle.phase, activeKeys: [key],
    transition: {...lifecycle.phase.transition!, preconditions: []},
    advancedControls: ['submission', 'argument_mapping', 'informed_voting'].map((item) => (
      {...lifecycle.phase.advancedControls[0]!, key: item, label: item, active: item === key}))}});
  const ticked = () => [...document.querySelectorAll<HTMLInputElement>('.phases-form input[type=checkbox]')].map((box) => box.checked);
  const sent: unknown[] = [];
  serve(at('submission'));
  const url = (path: string) => new URL(`/api/v1/admin/conversations/7/${path}`, globalThis.location.origin).toString();
  server.use(
    http.put(url('phase'), () => HttpResponse.json({data: {...phaseAdvanceFixture(), lifecycle: at('argument_mapping')}})),
    http.put(url('phases'), async ({request}) => {
      sent.push(await request.json());
      // Someone else moved it on in the meantime.
      serve(at('informed_voting'));
      return HttpResponse.json({error: {code: 'transition_conflict', message: 'server text'}}, {status: 409});
    }),
  );
  renderConsole();
  fireEvent.click(await screen.findByRole('button', {name: 'Advanced'}, {timeout: 10_000}));
  expect(ticked()).toEqual([true, false, false]);

  fireEvent.submit(document.querySelector('.phase-move-submit')!.closest('form')!);
  await waitFor(() => expect(ticked()).toEqual([false, true, false]));

  fireEvent.click(document.querySelectorAll('.phases-form input[type=checkbox]')[2]!);
  fireEvent.click(screen.getByRole('button', {name: 'Save phases'}));
  expect(await screen.findByText(testMessages['adminconv-phase-already-moved']!)).toBeVisible();
  expect(sent).toEqual([{activeKeys: ['argument_mapping', 'informed_voting'], sourceActiveKeys: ['argument_mapping']}]);
  await waitFor(() => expect(ticked()).toEqual([false, false, true]));
});
