import {Suspense} from 'react';
import {QueryClientProvider, type QueryClient} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {AdminInvitationsPage} from './admin-invitations-page';
import {AdminRolesPage} from './admin-roles-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';

/** Settings › Invitations and Roles: a request on its way cannot be sent twice, a removed
 *  row hands focus on and says what happened, and a status line describes the current
 *  choice only (pr-check #522 items). */

type Settings = components['schemas']['AdminSettings'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const SETTINGS_URL = url('/api/v1/admin/conversations/7/settings');
const INVITATIONS_URL = url('/api/v1/admin/conversations/7/invitations');

const settings: Settings = {
  conversation: {
    id: 7, slug: 'community-strategy', title: 'Community strategy',
    introHtml: '', outroHtml: '', introMarkdown: '', outroMarkdown: '', accessPolicy: 'invite_only',
    gated: true, gatingType: 'invite_only', announce: false, information: false,
    resultsShared: false, showUsernames: false, accessRequestText: null,
    phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation', reminderChannels: 'email', newStatementsClosed: false,
    polisId: 'polis-community-strategy',
  },
  recommendations: {tier: 'medium', tiers: [
    {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8}},
  ]},
  eligibility: {configured: false, eventId: '', label: null, policy: null},
  capabilities: {edit: true, switchDemo: false},
  accessChange: {roundStarted: false, peopleAffected: false},
  links: {self: SETTINGS_URL, lifecycle: '/admin/conversations/7'},
};

const invitation = (id: number, username: string) => (
  {id, username, createdAt: '2026-08-01T10:00:00Z', signedIn: false, addedAutomatically: false}
);

function serveInvitations(
  invitations: ReturnType<typeof invitation>[], manageInvitations = true,
  conversation: Partial<Settings['conversation']> = {},
  addInvitations = manageInvitations, withheld = 0,
) {
  const served = {...settings, conversation: {...settings.conversation, ...conversation}};
  server.use(http.get(SETTINGS_URL, () => HttpResponse.json({data: manageInvitations ? served
    : {...served, capabilities: {edit: false, switchDemo: false}}})));
  server.use(http.get(INVITATIONS_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', accessPolicy: 'invite_only'},
    invitations, withheld,
    capabilities: {manageInvitations, addInvitations},
    links: {self: INVITATIONS_URL, conversation: '/admin/conversations/7'},
  }})));
}

function renderPage(page: React.ReactNode, path: string, client: QueryClient = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">{page}</MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const politeRegion = () => document.querySelector('[aria-live="polite"]')!;

test('Add sends one batch however often it is pressed while the first is on its way', async () => {
  serveInvitations([]);
  const sent: unknown[] = [];
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  server.use(http.put(INVITATIONS_URL, async ({request}) => {
    sent.push(await request.json());
    await held;
    return HttpResponse.json({data: {
      outcome: {added: 1, alreadyPresent: 0, concurrentConflicts: 0, duplicateInputs: 0},
      invitations: [invitation(52, 'New editor')],
      links: {invitations: INVITATIONS_URL},
    }});
  }));
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const field = await screen.findByRole('textbox', {}, {timeout: 10_000});
  fireEvent.change(field, {target: {value: 'New editor'}});
  const form = field.closest('form')!;
  const add = within(form).getByRole('button');
  fireEvent.click(add);
  await waitFor(() => expect(add).toBeDisabled());
  // A second submit by Enter, while the first is pending, sends nothing.
  fireEvent.submit(form);
  fireEvent.submit(form);
  release();
  await screen.findByText('New editor');
  expect(sent).toHaveLength(1);
});

test('Remove hands focus to the next row and says which invitation went', async () => {
  serveInvitations([invitation(51, 'First editor'), invitation(52, 'Second editor')]);
  server.use(http.delete(url('/api/v1/admin/conversations/7/invitations/:inviteId'), () => {
    // Re-served without the removed row, as the server would after the delete.
    serveInvitations([invitation(52, 'Second editor')]);
    return HttpResponse.json({data: {
      invitationId: 51, removed: true, invitations: [invitation(52, 'Second editor')],
      links: {invitations: INVITATIONS_URL},
    }});
  }));
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const first = await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000});
  first.focus();
  fireEvent.click(first);

  const second = screen.getByRole('button', {name: /Second editor/});
  await waitFor(() => expect(second).toHaveFocus());
  expect(screen.queryByText('First editor')).toBeNull();
  expect(politeRegion()).toHaveTextContent('Invitation for First editor removed.');
});

test('removing the last invitation leaves focus on the empty-list line', async () => {
  serveInvitations([invitation(51, 'First editor')]);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  fireEvent.click(await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000}));
  await waitFor(() => expect(document.activeElement?.textContent).toMatch(/^No invit/));
  expect(politeRegion()).toHaveTextContent('Invitation for First editor removed.');
});

test('a moderator sees the invitation list with usernames, read-only: no add form, no Remove', async () => {
  // Owner, 2026-10-09: organizers stay in charge of invitations (the server refuses a
  // moderator's add and remove). Read-only means absent, not greyed out.
  serveInvitations([invitation(51, 'First editor'), invitation(52, 'Second editor')], false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  expect(await screen.findByText('First editor', {}, {timeout: 10_000})).toBeVisible();
  expect(screen.getByText('Second editor')).toBeVisible();
  expect(screen.queryByRole('textbox')).toBeNull();
  // (The frame's own log-out form is not the page's; the add form is the .admin-form section.)
  expect(document.querySelector('textarea, .admin-form')).toBeNull();
  expect(screen.queryByRole('button', {name: /First editor|Second editor/})).toBeNull();
  expect(document.querySelector('.admin-rows button')).toBeNull();
});

test('a moderator\'s invitation list has a heading of its own', async () => {
  // pr-check #540: the only h2 was the add form's, so a moderator got a bare list.
  serveInvitations([invitation(51, 'First editor')], false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const heading = await screen.findByRole('heading',
    {name: testMessages['admin-invitations-list-heading']!, level: 2}, {timeout: 10_000});
  expect(heading).toBeVisible();
  const list = screen.getByRole('region', {name: testMessages['admin-invitations-list-heading']!});
  expect(within(list).getByText('First editor')).toBeVisible();
  // The add form's heading is the organizer's only.
  expect(screen.queryByRole('heading', {name: testMessages['invites-add-heading']!})).toBeNull();
});

test('a moderator is told when the invitation list is not in effect, above the list', async () => {
  // pr-check #540 usability-1: the note sat inside the organizer-only form, so a moderator
  // read a list that admits nobody with no sign of it.
  serveInvitations([invitation(51, 'First editor')], false,
    {gated: false, gatingType: null, accessPolicy: 'public'});
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const heading = await screen.findByRole('heading',
    {name: testMessages['admin-invitations-list-heading']!, level: 2}, {timeout: 10_000});
  const note = screen.getByText(testMessages['admin-invitations-unavailable']!
    .replace('$1', testMessages['admin-access-admission-anyone']!));
  expect(note).toBeVisible();
  const order = [...document.querySelectorAll('.admin-note, h2')];
  expect(order.indexOf(note)).toBeLessThan(order.indexOf(heading));
  expect(order.indexOf(note)).toBeGreaterThanOrEqual(0);
});

test('an invite-only list shows no "not in effect" note to a moderator', async () => {
  serveInvitations([invitation(51, 'First editor')], false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  await screen.findByText('First editor', {}, {timeout: 10_000});
  expect(document.querySelector('.admin-note')).toBeNull();
});

const accessCodes = {gated: true, gatingType: 'voucher', accessPolicy: 'invite_only'} as const;

test('past the last participation phase an organizer gets no add form, is told why, and keeps Remove', async () => {
  // Owner Q135 (2026-12-09): invitations can be added only while a participation round is
  // still expected; the server says so with addInvitations. A control that cannot be used
  // is not shown; one line says why. Removing stays.
  serveInvitations([invitation(51, 'First editor')], true, {}, false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const remove = await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000});
  expect(remove).toBeEnabled();
  expect(screen.getByText(testMessages['accept-err-closed']!)).toBeVisible();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(document.querySelector('textarea, .admin-form')).toBeNull();
  expect(screen.queryByRole('heading', {name: testMessages['invites-add-heading']!})).toBeNull();
});

test('while a participation round is still expected the organizer has the add form and no closed line', async () => {
  serveInvitations([invitation(51, 'First editor')]);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  expect(await screen.findByRole('textbox', {}, {timeout: 10_000})).toBeEnabled();
  expect(screen.getByRole('heading', {name: testMessages['invites-add-heading']!})).toBeVisible();
  expect(screen.queryByText(testMessages['accept-err-closed']!)).toBeNull();
});

test('on an access-code consultation the invitation list is greyed, not removed, and Remove still works', async () => {
  // Owner, 2026-10-09: the Invitations tab is always shown; while invitations are not in
  // effect its content is greyed. Stored invitations may still need cleaning up, so an
  // organizer keeps Remove, as part of the muted list.
  // The server says adding is not possible here (addInvitations false, #406 part c); the
  // greyed form stays, with the "not in effect" line as its reason, not the closed line.
  serveInvitations([invitation(51, 'First editor'), invitation(52, 'Second editor')], true, accessCodes, false);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  let removed = 0;
  server.use(http.delete(url('/api/v1/admin/conversations/7/invitations/:inviteId'), () => {
    removed += 1;
    serveInvitations([invitation(52, 'Second editor')], true, accessCodes, false);
    return HttpResponse.json({data: {
      invitationId: 51, removed: true, invitations: [invitation(52, 'Second editor')],
      links: {invitations: INVITATIONS_URL},
    }});
  }));
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const remove = await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000});
  const note = screen.getByText(testMessages['admin-invitations-joined-only']!);
  expect(note).toBeVisible();
  // The note, the add form and the list sit in one muted block; the list is described by
  // the note, so a screen reader hears why it is grey.
  const muted = note.closest('.admin-muted')!;
  expect(muted).not.toBeNull();
  const list = screen.getByRole('region', {name: testMessages['admin-invitations-list-heading']!});
  expect(muted).toContainElement(list);
  expect(list).toHaveAttribute('aria-describedby', note.id);
  expect(within(list).getByText('First editor')).toBeVisible();
  // Adding is disabled; removing is not.
  expect(screen.getByRole('textbox')).toBeDisabled();
  expect(within(screen.getByRole('textbox').closest('form')!).getByRole('button')).toBeDisabled();
  expect(remove).toBeEnabled();
  fireEvent.click(remove);
  await waitFor(() => expect(screen.queryByText('First editor')).toBeNull());
  expect(removed).toBe(1);
  expect(screen.queryByText(testMessages['accept-err-closed']!)).toBeNull();
  // Only under wiki-based access is a removal asked about first.
  expect(confirmation).not.toHaveBeenCalled();
  confirmation.mockRestore();
});

test('on an access-code consultation a moderator reads the greyed list, with no Remove', async () => {
  serveInvitations([invitation(51, 'First editor')], false, accessCodes);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const name = await screen.findByText('First editor', {}, {timeout: 10_000});
  expect(name.closest('.admin-muted')).not.toBeNull();
  expect(document.querySelector('.admin-rows button')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
});

test('a moderator reads how many people who joined are on the list, not who', async () => {
  serveInvitations([], false, {}, false, 3);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const list = await screen.findByRole('region',
    {name: testMessages['admin-invitations-list-heading']!}, {timeout: 10_000});
  expect(within(list).getByText(/\b3\b/)).toBeVisible();
  expect(within(list).queryByText(testMessages['invites-empty']!)).toBeNull();
});

test('an organizer sees which invitations were added automatically', async () => {
  serveInvitations([{...invitation(51, 'First editor'), addedAutomatically: true}, invitation(52, 'Second editor')]);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const mark = testMessages['admin-invitations-automatic']!;
  expect((await screen.findByText('First editor', {}, {timeout: 10_000})).closest('li')).toHaveTextContent(mark);
  expect(screen.getByText('Second editor').closest('li')).not.toHaveTextContent(mark);
});

test('a live invitation list is not greyed', async () => {
  serveInvitations([invitation(51, 'First editor')]);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  await screen.findByText('First editor', {}, {timeout: 10_000});
  expect(document.querySelector('.admin-muted')).toBeNull();
  expect(screen.getByRole('textbox')).toBeEnabled();
});

const wikiBased = {gated: true, gatingType: 'wiki_based', accessPolicy: 'invite_only'} as const;

test('on a wiki-based consultation the invitation list is in effect: not greyed, and adding works', async () => {
  // #406 part c: under wiki-based access an invitation admits someone as well as the policy.
  serveInvitations([invitation(51, 'First editor')], true, wikiBased);
  const sent: unknown[] = [];
  server.use(http.put(INVITATIONS_URL, async ({request}) => {
    sent.push(await request.json());
    return HttpResponse.json({data: {
      outcome: {added: 1, alreadyPresent: 0, concurrentConflicts: 0, duplicateInputs: 0},
      invitations: [invitation(51, 'First editor'), invitation(52, 'New editor')],
      links: {invitations: INVITATIONS_URL},
    }});
  }));
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const box = await screen.findByRole('textbox', {}, {timeout: 10_000});
  expect(box).toBeEnabled();
  expect(document.querySelector('.admin-muted')).toBeNull();
  expect(document.querySelector('.admin-note')).toBeNull();
  fireEvent.change(box, {target: {value: 'New editor'}});
  fireEvent.submit(box.closest('form')!);

  await screen.findByText('New editor');
  expect(sent).toEqual([{usernames: ['New editor']}]);
});

test('on a wiki-based consultation Remove asks first, and does nothing when the answer is no', async () => {
  // Owner B5-8: without the invitation the person's access depends on the policy.
  serveInvitations([invitation(51, 'First editor')], true, wikiBased);
  let removed = 0;
  server.use(http.delete(url('/api/v1/admin/conversations/7/invitations/:inviteId'), () => {
    removed += 1;
    serveInvitations([], true, wikiBased);
    return HttpResponse.json({data: {
      invitationId: 51, removed: true, invitations: [], links: {invitations: INVITATIONS_URL},
    }});
  }));
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  const remove = await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000});
  fireEvent.click(remove);

  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(confirmation).toHaveBeenCalledWith(
    testMessages['admin-invitations-remove-wiki-confirm']!.replace('$1', 'First editor'));
  expect(removed).toBe(0);
  expect(screen.getByText('First editor')).toBeVisible();

  confirmation.mockReturnValue(true);
  fireEvent.click(remove);

  await waitFor(() => expect(screen.queryByText('First editor')).toBeNull());
  expect(confirmation).toHaveBeenCalledTimes(2);
  expect(removed).toBe(1);
  confirmation.mockRestore();
});

test('on an invite-only consultation Remove acts at once, without a question', async () => {
  serveInvitations([invitation(51, 'First editor')]);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  renderPage(<AdminInvitationsPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/invitations');

  fireEvent.click(await screen.findByRole('button', {name: /First editor/}, {timeout: 10_000}));

  await waitFor(() => expect(politeRegion()).not.toBeEmptyDOMElement());
  expect(confirmation).not.toHaveBeenCalled();
  confirmation.mockRestore();
});

test('a Roles result goes when another person or role is chosen', async () => {
  server.use(http.get(SETTINGS_URL, () => HttpResponse.json({data: settings})));
  renderPage(<AdminRolesPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/roles');

  const person = await screen.findByRole('combobox', {name: 'Participant'}, {timeout: 10_000});
  fireEvent.change(person, {target: {value: '23'}});
  fireEvent.click(screen.getByRole('checkbox', {name: /organizer/i}));
  const form = person.closest('form')!;
  fireEvent.submit(form);
  const status = within(form).getByRole('status');
  await waitFor(() => expect(status).not.toBeEmptyDOMElement());

  fireEvent.change(person, {target: {value: ''}});
  // The region stays mounted for the next result, but no longer speaks about the last one.
  expect(status).toBeEmptyDOMElement();
});

test('a Roles save reads the frame and the settings again', async () => {
  server.use(http.get(SETTINGS_URL, () => HttpResponse.json({data: settings})));
  const client = createQueryClient();
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  renderPage(<AdminRolesPage conversationId={7} csrfToken="t" />,
    '/admin/conversations/7/settings/roles', client);

  const person = await screen.findByRole('combobox', {name: 'Participant'}, {timeout: 10_000});
  fireEvent.change(person, {target: {value: '23'}});
  fireEvent.submit(person.closest('form')!);

  await waitFor(() => expect(invalidate).toHaveBeenCalledWith(
    expect.objectContaining({queryKey: ['admin-lifecycle', 7]}),
  ));
  expect(invalidate).toHaveBeenCalledWith(expect.objectContaining({queryKey: ['admin-settings', 7]}));
});
