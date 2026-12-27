import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminAccessCodesPage} from './admin-access-codes-page';
import {AdminInvitationsPage} from './admin-invitations-page';
import {
  AdminSettingsPage,
} from './admin-settings-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages, testPolicies} from '../../test/handlers';

type Settings = components['schemas']['AdminSettings'];

const SETTINGS_URL = new URL(
  '/api/v1/admin/conversations/7/settings', globalThis.location.origin,
).toString();

/** A consultation that anybody with an account can join: the widest answer, in
 *  Preparation, with somebody who could lose access (a participant or an invitation). */
const settings: Settings = {
  conversation: {
    id: 7, slug: 'community-strategy', title: 'Community strategy',
    introHtml: '<p>Shape the future.</p>', outroHtml: '', introMarkdown: 'Shape the future.', outroMarkdown: '', accessPolicy: 'public',
    gated: false, gatingType: null, announce: false, information: false,
    resultsShared: false, showUsernames: false, accessRequestText: null,
    phaseRoute: 'default_7', phaseRouteLabel: 'Full consultation', reminderChannels: 'email', newStatementsClosed: false,
    polisId: 'polis-community-strategy',
  },
  recommendations: {tier: 'medium', tiers: [
    {key: 'simple', label: 'Simple topic', quantities: {seed_statements: 5}},
    {key: 'medium', label: 'Medium topic', quantities: {seed_statements: 8}},
    {key: 'complex', label: 'Complex topic', quantities: {seed_statements: 12}},
  ]},
  eligibility: {
    configured: false, eventId: '', label: null, policy: null,
  },
  capabilities: {edit: true, switchDemo: false},
  accessChange: {roundStarted: false, peopleAffected: true},
  links: {self: SETTINGS_URL, lifecycle: '/admin/conversations/7'},
};

/** Invitation-list access with every stored visibility value on, in a round that has
 *  started. Nothing reads those values, so the page no longer offers them -- it only has
 *  to hand them back untouched. */
const startedSettings: Settings = {
  ...settings,
  conversation: {
    ...settings.conversation, accessPolicy: 'invite_only', gated: true,
    gatingType: 'invite_only', announce: true, information: true, resultsShared: true,
    accessRequestText: 'Write to the organizers.',
  },
  accessChange: {roundStarted: true, peopleAffected: true},
};

/** A row already stored as wiki-based with a policy: the only answer under which the
 *  eligibility fields show (#406 part b, answer 2b). */
const wikiSettings: Settings = {
  ...settings,
  conversation: {...settings.conversation, accessPolicy: 'invite_only', gated: true, gatingType: 'wiki_based'},
  eligibility: {...settings.eligibility, configured: true, eventId: 'meta-global', label: 'Active editors'},
};

function serve(payload: Settings) {
  server.use(http.get(SETTINGS_URL, () => HttpResponse.json({data: payload})));
}

/** Records every settings PUT the page makes, so "did not save yet" is an assertion
 *  about the wire rather than about the rendering. */
type ErrorBody = {error: {code: string; message: string; details?: unknown}};

function recordPuts(status = 200, body?: ErrorBody) {
  const sent: Record<string, unknown>[] = [];
  server.use(http.put(SETTINGS_URL, async ({request}) => {
    const payload = await request.json() as Record<string, unknown>;
    sent.push(payload);
    if (status !== 200) return HttpResponse.json(body, {status});
    return HttpResponse.json({data: {
      changed: true, changedFields: ['gated'],
      settings: {...settings, conversation: {...settings.conversation, ...payload}},
    }});
  }));
  return sent;
}

function renderPage(tab: 'basics' | 'access' = 'access') {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[`/admin/conversations/7/settings/${tab}`]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <AdminSettingsPage conversationId={7} csrfToken="test-csrf-token" tab={tab} />
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The Invitations tab is today's invitations page inside the Settings frame, so it is
 *  rendered through its own route rather than through `AdminSettingsPage`. */
function renderInvitationsPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/admin/conversations/7/settings/invitations']}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <AdminInvitationsPage conversationId={7} csrfToken="test-csrf-token" />
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The tab strip, which every tab carries. */
function tabs() {
  return screen.getByRole('navigation', {name: 'Settings'});
}

test('shows who can take part as one plain-worded choice per row', async () => {
  serve(settings);
  renderPage('access');

  expect(await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  const admission = screen.getByRole('group', {name: 'Who can take part'});
  expect(admission).toBeVisible();
  expect(screen.getByRole('radio', {name: 'Anyone with a Wikimedia account'})).toBeChecked();
  expect(screen.getByRole('radio', {name: /Only people on the invitation list/})).not.toBeChecked();
  expect(screen.getByRole('radio', {name: /Anyone with an access code/})).not.toBeChecked();
  // No internal value reaches the screen, and the combination the server refuses --
  // gated with no type -- cannot be expressed by a radio group.
  expect(screen.queryByText(/invite_only|gating type/i)).toBeNull();
  // Four answers, every one of them works: wiki-based is offered on every consultation
  // that is not a practice one (owner, 2026-12-09, S1).
  expect(within(admission).getAllByRole('radio')).toHaveLength(4);
  expect(within(admission).getByRole('radio', {name: testMessages['admin-access-admission-wiki']!}))
    .not.toBeChecked();
  // The tab's one command is the console's primary button.
  expect(screen.getByRole('button', {name: 'Save'})).toHaveClass('admin-button', 'admin-button--primary');
  // The visibility answers are gone from the page altogether, and their placeholder is a
  // gated-only line, so an ungated consultation shows neither.
  expect(screen.queryByRole('group', {name: 'What people without access can see'})).toBeNull();
  expect(screen.queryByText(/choosing what else people without access can see/)).toBeNull();
});

test('every tab is headed Settings, and no heading repeats the tab name', async () => {
  serve(settings);
  renderPage('basics');

  // The h1 says which section; the strip's current tab says which page of it, so no
  // heading under the strip names the tab again.
  expect(await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Basics'})).toBeNull();
  expect(within(tabs()).getByRole('link', {name: 'Basics'}))
    .toHaveAttribute('aria-current', 'page');
  // The numbered sections are the h2s, straight under the h1.
  expect(screen.getByRole('heading', {name: 'Description', level: 2})).toBeVisible();
});

test('the tab strip lists the four tabs in order and marks exactly one', async () => {
  serve(settings);
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(within(tabs()).getAllByRole('link').map((link) => link.textContent))
    .toEqual(['Basics', 'Access', 'Invitations', 'Roles']);
  // The third tab is named by who-gets-in; an ungated, ungated-type consultation has the
  // invitation list, so that is the tab.
  expect(within(tabs()).getAllByRole('link').map((link) => link.getAttribute('href')))
    .toEqual([
      '/admin/conversations/7/settings/basics',
      '/admin/conversations/7/settings/access',
      '/admin/conversations/7/settings/invitations',
      '/admin/conversations/7/settings/roles',
    ]);
  const current = within(tabs()).getAllByRole('link')
    .filter((link) => link.getAttribute('aria-current') === 'page');
  expect(current).toHaveLength(1);
  expect(current[0]).toHaveTextContent('Basics');
});

test.each([
  ['invite_only', false],
  ['wiki_based', false],
  [null, false],
  ['voucher', true],
] as const)('who-gets-in %s: Invitations is always in the strip, Access codes only for codes', async (gatingType, codes) => {
  // Owner, 2026-10-09: Invitations is always a tab (stored invitations can be read and
  // removed whatever the answer is); Access codes sits next to it on a code consultation.
  serve({...settings, conversation: {
    ...settings.conversation, gated: gatingType !== null, gatingType,
    accessPolicy: gatingType === 'voucher' ? 'invite_only' : 'public',
  }});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(within(tabs()).getAllByRole('link').map((link) => link.textContent)).toEqual(
    codes
      ? ['Basics', 'Access', 'Invitations', 'Access codes', 'Roles']
      : ['Basics', 'Access', 'Invitations', 'Roles'],
  );
  expect(within(tabs()).getByRole('link', {name: 'Invitations'}))
    .toHaveAttribute('href', '/admin/conversations/7/settings/invitations');
  if (codes) {
    // The address keeps its old word; only the name changed.
    expect(within(tabs()).getByRole('link', {name: 'Access codes'}))
      .toHaveAttribute('href', '/admin/conversations/7/settings/vouchers');
  }
  // "Voucher" is the old word; the strip no longer says it.
  expect(tabs()).not.toHaveTextContent(/voucher/i);
});

test('the access tab marks itself in the strip', async () => {
  serve(settings);
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: 'Access'})).toBeNull();
  expect(within(tabs()).getByRole('link', {name: 'Access'}))
    .toHaveAttribute('aria-current', 'page');
  expect(within(tabs()).getByRole('link', {name: 'Basics'}))
    .not.toHaveAttribute('aria-current');
});

test('the admission answer stays a choice once the round has started', async () => {
  serve(startedSettings);
  renderPage('access');

  expect(await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000}))
    .toBeVisible();
  // Owner Q134: a warning before Save, not a ban -- radios, no lock symbol.
  const admission = screen.getByRole('group', {name: testMessages['admin-access-admission-legend']!});
  expect(within(admission).getAllByRole('radio')).toHaveLength(4);
  expect(within(admission).getByRole('radio', {name: testMessages['admin-access-admission-invited']!}))
    .toBeChecked();
  expect(document.querySelector('form.settings-form [role="img"]')).toBeNull();
  // The visibility answers and the "how to ask for access" text are stored and read by
  // nothing, so the page no longer asks about them: no fieldset, no checkboxes, no field.
  expect(screen.queryByRole('group', {name: 'What people without access can see'})).toBeNull();
  expect(screen.queryByRole('checkbox', {name: 'The results'})).toBeNull();
  expect(screen.queryByRole('checkbox', {name: 'That this consultation exists'})).toBeNull();
  expect(screen.queryByRole('checkbox', {name: 'The introduction, phase and dates'})).toBeNull();
  expect(screen.queryByRole('checkbox', {name: /Show usernames in shared results/})).toBeNull();
  expect(screen.queryByRole('textbox', {name: 'How to ask for access'})).toBeNull();
  // What they promised is one muted line instead, beside the username-reveal one.
  const coming = screen.getByText(
    'Also coming: choosing what else people without access can see, and what to tell them'
    + ' — not available yet (#405)',
  );
  expect(coming).toBeVisible();
  expect(coming.tagName).toBe('P');
  expect(screen.getByText(
    'Also coming: participants choosing to show their username — not available yet (#405)',
  )).toBeVisible();
});

test('asks once before narrowing access and saves only after Continue', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: /Only people on the invitation list/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  expect(screen.getByText('Some people will lose access. Continue?')).toBeVisible();
  expect(sent).toHaveLength(0);

  expect(screen.getByRole('group', {name: 'Some people will lose access. Continue?'}))
    .toHaveFocus();
  fireEvent.click(screen.getByRole('button', {name: 'Cancel'}));
  expect(screen.queryByText('Some people will lose access. Continue?')).toBeNull();
  expect(screen.getByRole('radio', {name: /Only people on the invitation list/})).toBeChecked();
  // The button that held focus is gone; focus goes back to Save, not to the page.
  expect(screen.getByRole('button', {name: 'Save'})).toHaveFocus();

  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  fireEvent.click(screen.getByRole('button', {name: 'Continue'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'invite_only'});
});

test('the eligibility fields show only under wiki-based access', async () => {
  // A policy is checked only under wiki-based access, and the server clears the pair on any
  // other save (services/admin_settings.py), so a field that save would empty is not offered.
  serve(wikiSettings);
  renderPage('access');

  const policy = await screen.findByRole('combobox', {name: 'Eligibility policy'}, {timeout: 10_000});
  expect(policy).toHaveValue('Not blocked anywhere in the movement');
  fireEvent.click(screen.getByRole('radio', {name: /Only people on the invitation list/}));
  expect(screen.queryByRole('combobox', {name: 'Eligibility policy'})).toBeNull();
  expect(screen.queryByLabelText('Eligibility label')).toBeNull();
  fireEvent.click(screen.getByRole('radio', {name: 'Anyone with a Wikimedia account'}));
  expect(screen.queryByRole('combobox', {name: 'Eligibility policy'})).toBeNull();
});

test('an open consultation shows no eligibility fields, even with a stored policy', async () => {
  serve({...settings, eligibility: wikiSettings.eligibility});
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('combobox', {name: 'Eligibility policy'})).toBeNull();
  expect(screen.queryByLabelText('Eligibility label')).toBeNull();
});

test('a stored invitation list shows no eligibility fields', async () => {
  serve(startedSettings);
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByText('Eligibility policy')).toBeNull();
  expect(screen.queryByLabelText('Eligibility label')).toBeNull();
});

test('names a stored wiki-activity policy in words, not by its stored value', async () => {
  serve({...startedSettings, capabilities: {edit: false, switchDemo: false}, conversation: {
    ...startedSettings.conversation, gatingType: 'wiki_based',
  }});
  renderPage('access');

  expect(await screen.findByText('A policy based on wiki activity', {exact: false},
    {timeout: 10_000})).toBeVisible();
  expect(screen.queryByText(/wiki_based|Wiki policy/)).toBeNull();
});

test('an editable wiki-based row shows its answer selected, not three empty radios', async () => {
  serve(wikiSettings);
  renderPage('access');

  const wiki = await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000});
  expect(wiki).toBeChecked();
  expect(screen.getAllByRole('radio', {checked: true}).filter((radio) => radio.getAttribute('name') === 'admission'))
    .toEqual([wiki]);
});

test('a real row stored with another answer is offered the wiki-based one, with the picker under it', async () => {
  // Owner, 2026-12-09 (S1): offered on every consultation that is not a practice one.
  serve({...settings, conversation: {...settings.conversation, accessPolicy: 'invite_only', gated: true, gatingType: 'invite_only'}});
  renderPage('access');

  const wiki = await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000});
  expect(wiki).not.toBeChecked();
  expect(screen.queryByRole('combobox', {name: testMessages['admin-access-policy-label']!})).toBeNull();
  fireEvent.click(wiki);
  expect(await screen.findByRole('combobox', {name: testMessages['admin-access-policy-label']!})).toBeVisible();
});

test('choosing wiki-based and a policy saves both', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  fireEvent.click(await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000}));
  const box = await screen.findByRole('combobox', {name: testMessages['admin-access-policy-label']!});
  fireEvent.change(box, {target: {value: 'meta'}});
  fireEvent.click(screen.getByRole('option', {name: /movement/}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));
  // Wiki-based narrows who can take part, so the page asks first.
  fireEvent.click(await screen.findByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'wiki_based', eligibilityEventId: 'meta-global'});
});

const POLICIES_URL = new URL(
  '/api/v1/admin/eligibility-policies', globalThis.location.origin,
).toString();
const META_GLOBAL = testPolicies.find((policy) => policy.id === 'meta-global')!;

function policyBox() {
  return screen.findByRole('combobox', {name: testMessages['admin-access-policy-label']!});
}

async function saveNarrowing(sent: Record<string, unknown>[]) {
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));
  fireEvent.click(await screen.findByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));
  await waitFor(() => expect(sent).toHaveLength(1));
}

test('picking wiki-based starts the picker on the default policy, labelled with its title', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  fireEvent.click(await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000}));
  const box = await policyBox();
  await waitFor(() => expect(box).toHaveValue(META_GLOBAL.title));
  await saveNarrowing(sent);

  expect(sent[0]).toMatchObject({
    gated: true, gatingType: 'wiki_based', eligibilityEventId: 'meta-global',
    eligibilityLabel: META_GLOBAL.title,
  });
});

test('a stored policy is kept when wiki-based is picked', async () => {
  serve({...settings, eligibility: {
    ...settings.eligibility, configured: true, eventId: 'nlwiki-stemprocedure', label: 'Dutch voters',
  }});
  const sent = recordPuts();
  renderPage('access');

  fireEvent.click(await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000}));
  const stored = testPolicies.find((policy) => policy.id === 'nlwiki-stemprocedure')!;
  await waitFor(async () => expect(await policyBox()).toHaveValue(stored.title));
  await saveNarrowing(sent);

  expect(sent[0]).toMatchObject({eligibilityEventId: 'nlwiki-stemprocedure', eligibilityLabel: 'Dutch voters'});
});

test('a list without the default policy leaves the picker empty', async () => {
  server.use(http.get(POLICIES_URL, () => HttpResponse.json({data: {
    available: true, configured: true,
    policies: testPolicies.filter((policy) => policy.id !== 'meta-global'),
  }})));
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  fireEvent.click(await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000}));
  const box = await policyBox();
  // The list is there -- "no eligibility check" and the two other policies are offered --
  // and none of them was chosen.
  fireEvent.click(box);
  expect(within(await screen.findByRole('listbox')).getAllByRole('option')).toHaveLength(1 + (testPolicies.length - 1));
  expect(box).toHaveValue('');
  await saveNarrowing(sent);

  expect(sent[0]).toMatchObject({gatingType: 'wiki_based', eligibilityEventId: '', eligibilityLabel: ''});
});

test('after the organizer chose no eligibility check, the default is not put back', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  const wiki = await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000});
  fireEvent.click(wiki);
  const box = await policyBox();
  await waitFor(() => expect(box).toHaveValue(META_GLOBAL.title));
  fireEvent.click(box);
  fireEvent.click(screen.getByRole('option', {name: testMessages['admin-access-policy-none']!}));
  expect(box).toHaveValue('');

  // Away from wiki-based and back, in the same visit: still none.
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  fireEvent.click(wiki);
  expect(await policyBox()).toHaveValue('');
  await saveNarrowing(sent);

  expect(sent[0]).toMatchObject({gatingType: 'wiki_based', eligibilityEventId: '', eligibilityLabel: ''});
});

test('the default policy is not applied while the question before Save is open', async () => {
  // canivote's list arrives only after Save was pressed.
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  server.use(http.get(POLICIES_URL, async () => {
    await held;
    return HttpResponse.json({data: {available: true, configured: true, policies: testPolicies}});
  }));
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  fireEvent.click(await screen.findByRole('radio', {name: testMessages['admin-access-admission-wiki']!}, {timeout: 10_000}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));
  expect(screen.getByRole('group', {name: testMessages['admin-access-narrowing-confirm']!})).toBeVisible();

  release();
  const box = await policyBox();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(box).toHaveValue('');
  expect(screen.getByRole('group', {name: testMessages['admin-access-narrowing-confirm']!})).toBeVisible();
  expect(sent).toHaveLength(0);

  // The question gone, the default is applied as on any other visit.
  fireEvent.click(screen.getByRole('button', {name: testMessages['common-cancel']!}));
  await waitFor(() => expect(box).toHaveValue(META_GLOBAL.title));
});

test('a Save the fresh read would have asked about is not sent: the question opens first', async () => {
  // Loaded while nobody could lose access, so Save asks nothing.
  serve({...settings, accessChange: {roundStarted: false, peopleAffected: false}});
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  // Somebody joined since.
  serve(settings);
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  const question = await screen.findByRole('group', {name: testMessages['admin-access-narrowing-confirm']!});
  await waitFor(() => expect(question).toHaveFocus());
  expect(sent).toHaveLength(0);
  expect(screen.getByRole('status')).toBeEmptyDOMElement();

  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'invite_only'});
});

test('the plain question does not stand for the one asked once the round has started', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));
  expect(screen.getByRole('group', {name: testMessages['admin-access-narrowing-confirm']!})).toBeVisible();
  // The round started while the plain question was open.
  serve({...settings, accessChange: {roundStarted: true, peopleAffected: true}});
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));

  await screen.findByRole('group', {name: testMessages['admin-access-started-confirm']!});
  expect(sent).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));
  await waitFor(() => expect(sent).toHaveLength(1));
});

test('once the round has started the question before Save says so', async () => {
  serve(startedSettings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-voucher']!}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  expect(screen.getByRole('group', {name: testMessages['admin-access-started-confirm']!}))
    .toHaveFocus();
  expect(screen.queryByText(testMessages['admin-access-narrowing-confirm']!)).toBeNull();
  expect(sent).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-access-narrowing-continue']!}));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'voucher'});
});

test('before the round starts the question is the plain narrowing one', async () => {
  serve(settings);
  recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  expect(screen.getByRole('group', {name: testMessages['admin-access-narrowing-confirm']!}))
    .toBeVisible();
  expect(screen.queryByText(testMessages['admin-access-started-confirm']!)).toBeNull();
});

test.each([
  ['in Preparation', false],
  ['after the round started', true],
])('a narrower answer saves unasked while nobody can lose access (%s)', async (_stage, roundStarted) => {
  // Nobody joined and no invitation is stored: there is nobody to warn about.
  serve({...settings, accessChange: {roundStarted, peopleAffected: false}});
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'invite_only'});
  expect(screen.queryByRole('button', {name: testMessages['admin-access-narrowing-continue']!})).toBeNull();
});

test('widening saves at once, without the question', async () => {
  serve({
    ...settings,
    conversation: {
      ...settings.conversation, accessPolicy: 'invite_only', gated: true,
      gatingType: 'invite_only',
    },
  });
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: 'Anyone with a Wikimedia account'}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: false, gatingType: null});
  expect(screen.queryByText('Some people will lose access. Continue?')).toBeNull();
});

test('a refused switch out of Practice is said beside Save on Basics, in the server\'s words', async () => {
  // The one refusal `access_settings_locked` still names: a practice consultation whose
  // round has started stays one (Q117). The fixture sentence is not the server's.
  serve({...settings, capabilities: {edit: true, switchDemo: true},
    conversation: {...settings.conversation, accessPolicy: 'demo'}});
  const sent = recordPuts(409, {error: {
    code: 'access_settings_locked',
    message: 'Fixture refusal sentence.',
    details: {field: 'access_policy'},
  }});
  renderPage('basics');

  const mode = await screen.findByRole('combobox', {name: testMessages['admin-label-access']!}, {timeout: 10_000});
  fireEvent.change(mode, {target: {value: 'public'}});
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  // The server's own sentence, not a second copy of it in the front end.
  const refusal = await screen.findByText('Fixture refusal sentence.');
  expect(refusal).toHaveAttribute('role', 'alert');
  expect(mode).toHaveValue('public');
});

test('maps a field refusal to its field and keeps what was typed', async () => {
  serve(settings);
  const sent = recordPuts(400, {error: {
    code: 'validation_failed',
    message: 'Check the highlighted settings.',
    details: {fields: {title: ['Write a title up to 255 characters.']}},
  }});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  const title = screen.getByRole('textbox', {name: 'Title'});
  fireEvent.change(title, {target: {value: 'A retitled consultation'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  // Once in the summary that takes focus, once beside the field it is about.
  const refusal = await screen.findAllByText('Write a title up to 255 characters.');
  expect(refusal).toHaveLength(2);
  expect(screen.getByRole('alert')).toHaveTextContent('Write a title up to 255 characters.');
  expect(title).toHaveAttribute('aria-invalid', 'true');
  expect(title).toHaveAttribute('aria-describedby', refusal[1]?.id);
  expect(title).toHaveValue('A retitled consultation');
});

test('asks before swapping one gate for another, which also takes access away', async () => {
  serve({
    ...settings,
    conversation: {
      ...settings.conversation, accessPolicy: 'invite_only', gated: true,
      gatingType: 'invite_only',
    },
  });
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: /Anyone with an access code/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  // Everybody on the invitation list loses access when the gate becomes a voucher.
  expect(screen.getByText('Some people will lose access. Continue?')).toBeVisible();
  expect(sent).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', {name: 'Continue'}));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'voucher'});
});

test('drops the question when the answer stops narrowing', async () => {
  serve(settings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: /Only people on the invitation list/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  expect(screen.getByText('Some people will lose access. Continue?')).toBeVisible();

  // Putting the widest answer back leaves the question with nothing left to ask about.
  fireEvent.click(screen.getByRole('radio', {name: 'Anyone with a Wikimedia account'}));
  expect(screen.queryByText('Some people will lose access. Continue?')).toBeNull();
  expect(screen.getByRole('button', {name: 'Save'})).toBeVisible();
  expect(sent).toHaveLength(0);
});

test('what is not available yet is prose, not a control that does nothing', async () => {
  // This test used to click a greyed radio and check that nothing happened. The option is
  // gone, so what is pinned now is that the "also coming" lines are inert: no role, no
  // tab stop, nothing to click, and no effect on what a save sends.
  serve({...startedSettings, conversation: {...startedSettings.conversation, showUsernames: true}});
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  for (const note of [
    screen.getByText(
      'Also coming: choosing what else people without access can see, and what to tell them'
      + ' — not available yet (#405)',
    ),
    screen.getByText(
      'Also coming: participants choosing to show their username — not available yet (#405)',
    ),
  ]) {
    expect(note).not.toHaveAttribute('tabindex');
    expect(note).not.toHaveAttribute('role');
    expect(note.querySelector('input, button, a, [role]')).toBeNull();
  }
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  // Every stored value behind those lines goes back exactly as it was read: the endpoint
  // takes one complete key set and would refuse the save without them, and a default would
  // quietly rewrite what an organizer set before the controls went away.
  expect(sent[0]).toMatchObject({
    announce: true, information: true, resultsShared: true, showUsernames: true,
    accessRequestText: 'Write to the organizers.',
  });
  expect(await screen.findByText('Settings saved.')).toBeVisible();
});

test('an organizer is never offered the Practice Environment', async () => {
  serve(settings);
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('combobox', {name: /^Access$/})).toBeNull();
  expect(screen.queryByRole('option', {name: 'Practice'})).toBeNull();
  expect(screen.queryByText('Practice Environment')).toBeNull();
});

test('an organizer sees a practice item as a fact with its fixed answer', async () => {
  serve({...settings, conversation: {...settings.conversation, accessPolicy: 'demo'}});
  const sent = recordPuts();
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.getByText('Practice Environment')).toBeVisible();
  expect(screen.getByText('Anyone, including people who are not logged in')).toBeVisible();
  // The fixed answer reads as the answer to its question, and the fact comes before it.
  expect(within(screen.getByRole('group', {name: 'Who can take part'}))
    .getByText('Anyone, including people who are not logged in')).toBeVisible();
  expect(screen.getByText('Practice Environment').compareDocumentPosition(
    screen.getByRole('group', {name: 'Who can take part'}),
  ) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // One fixed answer: nothing to choose, so no radio and no select.
  expect(screen.queryAllByRole('radio', {name: /invitation list|access code/})).toHaveLength(0);
  expect(screen.queryByRole('combobox', {name: /^Access$/})).toBeNull();

  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({accessPolicy: 'demo', gated: false, gatingType: null});
});

test('a site admin moves an item into the Practice Environment and sees its fixed answer', async () => {
  serve({...settings, capabilities: {edit: true, switchDemo: true}});
  const sent = recordPuts();
  renderPage('basics');

  const mode = await screen.findByRole('combobox', {name: /^Access$/}, {timeout: 10_000});
  expect(screen.queryByRole('radio', {name: /Only people on the invitation list/})).toBeNull();
  fireEvent.change(mode, {target: {value: 'demo'}});

  // Once Practice is selected the admission row states its one answer instead of offering
  // gates the server would refuse.
  expect(screen.getByText('Anyone, including people who are not logged in')).toBeVisible();
  expect(screen.queryByRole('radio', {name: /Only people on the invitation list/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({accessPolicy: 'demo', gated: false, gatingType: null});
});

test('a site admin sees the switch, not the fact, on a practice item', async () => {
  serve({...settings, capabilities: {edit: true, switchDemo: true},
    conversation: {...settings.conversation, accessPolicy: 'demo'}});
  renderPage('basics');

  const mode = await screen.findByRole('combobox', {name: /^Access$/}, {timeout: 10_000});
  expect(mode).toHaveValue('demo');
  // The section heading is the item's own name; the fact is stated inside it, not beside it.
  expect(screen.getByRole('heading', {name: 'Practice Environment'})).toBeVisible();
  fireEvent.change(mode, {target: {value: 'public'}});
});

test('on Access a role that may not edit sees the values as text and no Save', async () => {
  serve({...settings, capabilities: {edit: false, switchDemo: false},
    eligibility: {...settings.eligibility, configured: true, eventId: 'meta-global', label: 'Active editors'}});
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  // No disabled controls and no note about the role: the values, as text.
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByText(/inspect but not change/)).toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getByText('Anyone with a Wikimedia account')).toBeVisible();
  // An open consultation checks no policy (#406 part b), so a stored one is not shown.
  expect(screen.queryByText('meta-global')).toBeNull();
  expect(screen.queryByRole('button', {name: 'Save'})).toBeNull();
});

test.each([
  ['auto_approve', 'Auto-approve: others can respond straight away'],
  ['moderate', 'Moderate every statement: others can respond once a moderator approves it'],
])('on Basics a moderator sees every setting as text, the moderation answer (%s) included, and no Save', async (mode, shown) => {
  // Strict moderation is organizer-only (owner, 2026-10-09; the server refuses a moderator's
  // policy PUT with 403). A moderator sees the stored answer as text, like every other
  // setting on the tab, and with nothing to save there is no Save at all.
  const policy = recordPolicyPuts();
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: workspace(mode)})));
  serve({...settings, capabilities: {edit: false, switchDemo: false}});
  const settingsPuts = recordPuts();
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Moderation settings', level: 2}, {timeout: 10_000});
  const approval = await screen.findByText('New participant statements', {selector: '.access-answer-legend'});
  expect(approval.nextElementSibling).toHaveTextContent(shown);
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByText('Community strategy', {selector: '.settings-value'})).toBeVisible();
  // The introduction as participants see it: rendered, not its HTML source.
  expect(screen.getByText('Shape the future.', {selector: '.intro-text p'})).toBeVisible();
  expect(screen.queryByText('<p>Shape the future.</p>')).toBeNull();
  expect(screen.getByText('Medium topic')).toBeVisible();
  expect(screen.queryByRole('button', {name: /Save/})).toBeNull();
  expect(policy).toHaveLength(0);
  expect(settingsPuts).toHaveLength(0);
});

test('the moderation choice works while the statements cannot be read', async () => {
  // `capabilities.moderate` says whether the statements could be read from the voting
  // service; it does not decide whether the policy can be set. The stored mode does.
  const policy = recordPolicyPuts();
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: {
    ...workspace('auto_approve'), capabilities: {moderate: false, seed: true},
    dataAvailability: {statements: false},
  }})));
  serve(settings);
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));
  await waitFor(() => expect(policy).toHaveLength(1));
});

test('on Basics a viewer who may not edit gets no Save while the policy is unknown', async () => {
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: {
    ...workspace('moderate'),
    moderationPolicy: {mode: null, newStatements: null, available: false},
  }})));
  serve({...settings, capabilities: {edit: false, switchDemo: false}});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Moderation settings', level: 2}, {timeout: 10_000});
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByRole('button', {name: 'Save'})).toBeNull();
});

test('shows a refusal of the admission answer once, under the group', async () => {
  serve(settings);
  const sent = recordPuts(400, {error: {
    code: 'validation_failed',
    message: 'Check the highlighted settings.',
    details: {fields: {gatingType: ['Choose invite_only, voucher, or wiki_based.']}},
  }});
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  // Once in the summary, once under the group -- and the description the choices point at
  // is the one that is actually rendered.
  const refusal = await screen.findAllByText('Choose invite_only, voucher, or wiki_based.');
  expect(refusal).toHaveLength(2);
  const anyone = screen.getByRole('radio', {name: 'Anyone with a Wikimedia account'});
  expect(anyone).toHaveAttribute('aria-invalid', 'true');
  expect(anyone).toHaveAttribute('aria-describedby', refusal[1]?.id);
});

test('renders its labels from the catalogue, not from source literals', async () => {
  server.use(http.get(
    new URL('/api/v1/i18n/:locale', globalThis.location.origin).toString(),
    () => HttpResponse.json({
      ...testMessages,
      'admin-settings-heading': 'CATALOGUE SETTINGS',
      'admin-access-heading': 'CATALOGUE ACCESS',
      'admin-access-admission-legend': 'CATALOGUE WHO TAKES PART',
      'admin-access-admission-anyone': 'CATALOGUE ANYONE',
    }),
  ));
  serve(settings);
  renderPage('access');

  expect(await screen.findByRole('heading', {name: 'CATALOGUE SETTINGS', level: 1},
    {timeout: 10_000})).toBeVisible();
  expect(screen.getByRole('group', {name: 'CATALOGUE WHO TAKES PART'})).toBeVisible();
  expect(screen.getByRole('radio', {name: 'CATALOGUE ANYONE'})).toBeChecked();
  expect(within(tabs()).getByRole('link', {name: 'CATALOGUE ACCESS'})).toBeVisible();
});

test('the eligibility fields live on Access, and Basics says nothing about them', async () => {
  serve({...settings, eligibility: {...settings.eligibility, configured: true, eventId: 'meta-global'}});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByText('Eligibility policy')).toBeNull();
});

test('Basics carries the texts, the topic size and the CC0 line', async () => {
  serve(settings);
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.getByRole('textbox', {name: 'Title'})).toHaveValue('Community strategy');
  expect(screen.getByRole('radio', {name: /Medium topic/})).toBeChecked();
  expect(screen.getByRole('radio', {name: /Complex topic/})).toBeVisible();
  // Admin-written texts meant for publication are CC0, built as on the join screen.
  const licence = screen.getByText(/^Texts you write here are released into the public domain/);
  expect(licence).toBeVisible();
  const link = within(licence).getByRole('link', {name: /^CC0/});
  expect(link).toHaveAttribute('href', 'https://creativecommons.org/publicdomain/zero/1.0/');
  // The access half is on the other tab, not here.
  expect(screen.queryByRole('group', {name: 'Who can take part'})).toBeNull();
});

test('Basics names the one thing that is not built yet', async () => {
  serve(settings);
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  // Scoped to the page: the console frame carries two "Also coming" lines of its own
  // (#477), both outside <main>.
  const lines = within(screen.getByRole('main')).getAllByText(/^Also coming:/);
  expect(lines).toHaveLength(1);
  expect(lines.map((line) => line.textContent)).toEqual([
    'Also coming: the language the consultation is written in — not available yet (#513)',
  ]);
  for (const line of lines) {
    // A control whose value nothing reads is not a control: muted like the frame's own
    // lines, in English, and nothing to tab into.
    expect(line).toHaveClass('admin-shell__coming');
    expect(line).toHaveAttribute('lang', 'en');
    // Not inside a control, and not itself focusable. `<main tabindex="-1">` is the frame's
    // skip target, not a control these lines live in.
    expect(line.closest('a, button')).toBeNull();
    expect(line).not.toHaveAttribute('tabindex');
    expect(line.parentElement?.closest('a, button, [tabindex]:not(main)')).toBeNull();
  }
});

const STATEMENTS_URL = new URL(
  '/api/v1/admin/conversations/7/statements', globalThis.location.origin,
).toString();
const POLICY_URL = new URL(
  '/api/v1/admin/conversations/7/statement-moderation-policy', globalThis.location.origin,
).toString();

function workspace(mode: string) {
  return {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    statements: {pending: [], approved: [], hidden: []},
    moderationPolicy: {
      mode, newStatements: mode === 'moderate' ? 'pending' : 'approved', available: true,
    },
    dataAvailability: {statements: true},
    seeding: {allowed: true, lockReason: null, maxStatementsPerImport: 20, maxCharactersPerStatement: 280},
    capabilities: {moderate: true, seed: true},
    links: {self: '/api/v1/admin/conversations/7/statements', lifecycle: '/admin/conversations/7'},
  };
}

/** Serves the statements workspace the Approval control reads its state from (decisions.md
 *  a), and records every moderation-policy PUT. */
function recordPolicyPuts() {
  const sent: Record<string, unknown>[] = [];
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: workspace('auto_approve')})));
  server.use(http.put(POLICY_URL, async ({request}) => {
    const payload = await request.json() as Record<string, unknown>;
    sent.push(payload);
    return HttpResponse.json({data: {
      mode: payload.mode, changed: true, reconciledStatements: 0,
      workspace: workspace(String(payload.mode)),
    }});
  }));
  return sent;
}

test('Basics has one Save button, at the bottom, and the Approval section has none', async () => {
  recordPolicyPuts();
  serve(settings);
  renderPage('basics');

  await screen.findByRole('radio', {name: /^Moderate every statement/}, {timeout: 10_000});
  const buttons = within(screen.getByRole('main')).getAllByRole('button');
  expect(buttons.map((button) => button.textContent)).toEqual(['Save']);
  const save = buttons[0]!;
  // Every control on the tab is in the one form the Save submits, and none comes after it.
  const form = save.closest('form');
  expect(form).not.toBeNull();
  expect(form?.querySelectorAll('form')).toHaveLength(0);
  const main = within(screen.getByRole('main'));
  for (const control of [...main.getAllByRole('textbox'), ...main.getAllByRole('radio'),
    ...main.queryAllByRole('checkbox')]) {
    expect(control.closest('form')).toBe(form);
    expect(control.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }
  const section = screen.getByRole('region', {name: 'Moderation settings'});
  expect(within(section).queryByRole('button')).toBeNull();
});

test('the sections of Basics are headed in sentence case, with no number', async () => {
  recordPolicyPuts();
  serve(settings);
  renderPage('basics');

  const heading = await screen.findByRole('heading', {name: 'Moderation settings', level: 2},
    {timeout: 10_000});
  expect(heading.textContent).toBe('Moderation settings');
  const section = screen.getByRole('region', {name: 'Moderation settings'});
  // A section of the settings form, like the others, headed by its h2 alone.
  expect(section.parentElement).toHaveClass('settings-form');
  expect(section.firstElementChild).toBe(heading);
  for (const name of ['Description', 'Complexity tier', 'Moderation settings']) {
    expect(screen.getByRole('heading', {name, level: 2})).toBeVisible();
  }
  expect(within(screen.getByRole('main')).queryByText(/^0\d$/)).toBeNull();
});

test('changing only the moderation choice sends only the policy request', async () => {
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts();
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  expect(approval).not.toBeChecked();
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(policy).toHaveLength(1));
  // The moderation policy is not one of the fields the settings endpoint takes, so it
  // keeps its own endpoint and its own body.
  expect(policy[0]).toEqual({mode: 'moderate'});
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved.'));
  expect(settingsPuts).toHaveLength(0);
  expect(screen.getByRole('radio', {name: /^Moderate every statement/})).toBeChecked();
});

test('the moderation choice shows the stored mode as a group and switches back to auto-approve', async () => {
  const policy = recordPolicyPuts();
  server.use(http.get(STATEMENTS_URL, () => HttpResponse.json({data: workspace('moderate')})));
  serve(settings);
  renderPage('basics');

  const moderate = await screen.findByRole('radio', {name: /^Moderate every statement/}, {timeout: 10_000});
  // Catches an inverted checked state, which the other tests (all from auto-approve) miss.
  const group = moderate.closest('fieldset')!;
  expect(within(group as HTMLElement).getAllByRole('radio')).toHaveLength(2);
  expect(moderate).toBeChecked();
  const auto = within(group as HTMLElement).getAllByRole('radio').find((radio) => radio !== moderate)!;
  expect(auto).not.toBeChecked();
  fireEvent.click(auto);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(policy).toEqual([{mode: 'auto_approve'}]));
});

test('changing a setting and the moderation choice sends both requests on the one Save', async () => {
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts();
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  fireEvent.change(screen.getByRole('textbox', {name: 'Title'}), {target: {value: 'A new title'}});
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(policy).toHaveLength(1));
  expect(settingsPuts).toHaveLength(1);
  expect(settingsPuts[0]).toMatchObject({title: 'A new title'});
  expect(policy[0]).toEqual({mode: 'moderate'});
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved.'));
});

test('changing only a setting sends only the settings request', async () => {
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts();
  renderPage('basics');

  await screen.findByRole('radio', {name: /^Moderate every statement/}, {timeout: 10_000});
  fireEvent.change(screen.getByRole('textbox', {name: 'Title'}), {target: {value: 'A new title'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved.'));
  expect(settingsPuts).toHaveLength(1);
  expect(policy).toHaveLength(0);
});

test('a refused settings request stops the Save before the policy request', async () => {
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts(400, {error: {
    code: 'validation_failed',
    message: 'Check the highlighted settings.',
    details: {fields: {title: ['Give the consultation a title.']}},
  }});
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  fireEvent.change(screen.getByRole('textbox', {name: 'Title'}), {target: {value: 'x'}});
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(settingsPuts).toHaveLength(1));
  expect((await screen.findAllByText('Give the consultation a title.')).length).toBeGreaterThan(0);
  expect(policy).toHaveLength(0);
  // The unsaved answer is kept for the next attempt.
  expect(screen.getByRole('radio', {name: /^Moderate every statement/})).toBeChecked();
});

test('a refused policy request is said on the status line', async () => {
  recordPolicyPuts();
  server.use(http.put(POLICY_URL, () => HttpResponse.json(
    {error: {code: 'upstream_unavailable', message: 'The moderation baseline could not be reconciled safely.'}},
    {status: 502},
  )));
  serve(settings);
  const settingsPuts = recordPuts();
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Could not update moderation settings. Check server logs for details.',
  );
  expect(settingsPuts).toHaveLength(0);
  expect(screen.getByRole('status')).toBeEmptyDOMElement();
});

test('a partial save says both: the settings saved, the policy not', async () => {
  recordPolicyPuts();
  server.use(http.put(POLICY_URL, () => HttpResponse.json(
    {error: {code: 'upstream_unavailable', message: 'The moderation baseline could not be reconciled safely.'}},
    {status: 502},
  )));
  serve(settings);
  const settingsPuts = recordPuts();
  renderPage('basics');

  const approval = await screen.findByRole('radio', {name: /^Moderate every statement/},
    {timeout: 10_000});
  fireEvent.change(screen.getByRole('textbox', {name: 'Title'}), {target: {value: 'A new title'}});
  fireEvent.click(approval);
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Could not update moderation settings. Check server logs for details.',
  );
  expect(settingsPuts).toHaveLength(1);
  expect(screen.getByRole('status')).toHaveTextContent('Settings saved.');
});

test('the Access tab has no Approval control and no Practice switch', async () => {
  serve({...settings, capabilities: {edit: true, switchDemo: true}});
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('radio', {name: /^Moderate every statement/})).toBeNull();
  expect(screen.queryByRole('combobox', {name: /^Access$/})).toBeNull();
  expect(screen.queryByRole('textbox', {name: 'Title'})).toBeNull();
});

test('a practice item shows no eligibility fields and no admission group on Access', async () => {
  serve({...settings, conversation: {...settings.conversation, accessPolicy: 'demo'},
    eligibility: {...settings.eligibility, configured: true, eventId: 'meta-global'}});
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  // A practice item checks no policy (#406 part b, answer 2b).
  expect(screen.queryByRole('combobox', {name: 'Eligibility policy'})).toBeNull();
  // The fixed answer is stated on Basics; here there is no question to offer.
  expect(screen.queryByRole('group', {name: 'Who can take part'})).toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
  expect(within(screen.getByRole('main')).queryByText(/^Also coming:/)).toBeNull();
});

test('saving Basics sends the Access fields back as they were loaded', async () => {
  // The endpoint takes one of three complete key sets, so a save from either tab has to
  // carry the fields the other tab owns. Last write wins, so they go back untouched.
  serve({...settings, eligibility: {...settings.eligibility, configured: true, eventId: 'meta-global', label: 'Active editors'}});
  const sent = recordPuts();
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.change(screen.getByRole('textbox', {name: 'Title'}), {target: {value: 'A new title'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({
    title: 'A new title',
    eligibilityEventId: 'meta-global',
    eligibilityLabel: 'Active editors',
    gated: false,
    gatingType: null,
    accessPolicy: 'public',
    announce: false, information: false, resultsShared: false, showUsernames: false,
    accessRequestText: null,
  });
});

test('saving Access sends the Basics fields back as they were loaded', async () => {
  serve(wikiSettings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  const policy = await screen.findByRole('combobox', {name: 'Eligibility policy'});
  fireEvent.change(policy, {target: {value: 'dutch'}});
  fireEvent.click(screen.getByRole('option', {name: /Voting eligibility on Dutch Wikipedia/}));
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({
    eligibilityEventId: 'nlwiki-stemprocedure',
    // The organizer's own label stays when another policy is chosen.
    eligibilityLabel: 'Active editors',
    title: 'Community strategy',
    introMarkdown: 'Shape the future.',
    outroMarkdown: '',
    accessPolicy: 'invite_only',
    recommendationTier: 'medium',
  });
});

test('on an access-code consultation, Invitations is a tab of its own and marks itself', async () => {
  // `…/settings/invitations` is a tab for every gating type: on a code consultation it sits
  // next to Access codes, and its own page marks it, not Access codes.
  serve({...settings, conversation: {
    ...settings.conversation, gated: true, gatingType: 'voucher', accessPolicy: 'invite_only',
  }});
  renderInvitationsPage();

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('heading', {name: 'Invitations'})).toBeNull();
  expect(within(tabs()).getByRole('link', {name: 'Invitations'}))
    .toHaveAttribute('aria-current', 'page');
  expect(within(tabs()).getByRole('link', {name: 'Access codes'}))
    .not.toHaveAttribute('aria-current');
});

test.each([
  ['voucher', 'invitations', 'Invitations'],
  ['voucher', 'vouchers', 'Access codes'],
  ['invite_only', 'invitations', 'Invitations'],
  ['invite_only', 'vouchers', 'Access codes'],
] as const)('a %s consultation on the %s page marks exactly that tab as current', async (
  gatingType, page, label,
) => {
  // Each page marks its own tab, once. The Access codes page, reached by an old link after
  // the answer changed from codes, still shows its own tab, so the strip says where you are.
  serve({...settings, conversation: {
    ...settings.conversation, gated: true, gatingType, accessPolicy: 'invite_only',
  }});
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[`/admin/conversations/7/settings/${page}`]}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            {page === 'invitations'
              ? <AdminInvitationsPage conversationId={7} csrfToken="test-csrf-token" />
              : <AdminAccessCodesPage conversationId={7} csrfToken="test-csrf-token" />}
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  const current = within(tabs()).getAllByRole('link')
    .filter((link) => link.getAttribute('aria-current') === 'page');
  expect(current).toHaveLength(1);
  expect(current[0]).toHaveTextContent(label);
});

// ── Announce (#406 part f; owner B5-3) ────────────────────────────────────────

function announceBox() {
  return screen.queryByRole('checkbox', {name: testMessages['admin-access-announce-label']!});
}

test('Announce is offered only under a restricted answer, and a Save sends the tick', async () => {
  serve({...settings, accessChange: {roundStarted: false, peopleAffected: false}});
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  // Anyone can take part: the consultation is in the overview anyway, nothing to announce.
  expect(announceBox()).toBeNull();

  for (const kind of ['invited', 'voucher', 'wiki'] as const) {
    fireEvent.click(screen.getByRole('radio', {name: testMessages[`admin-access-admission-${kind}`]!}));
    expect(announceBox()).not.toBeChecked();
  }
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-anyone']!}));
  expect(announceBox()).toBeNull();

  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-voucher']!}));
  const box = announceBox()!;
  expect(box).toHaveAccessibleDescription(testMessages['admin-access-announce-hint']!);
  fireEvent.click(box);
  expect(box).toBeChecked();
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'voucher', announce: true});
  // The receipt is what shows afterwards: still ticked, read from the server's answer.
  await waitFor(() => expect(announceBox()).toBeChecked());
});

test('Announce shows the stored answer and unticking it saves without a question', async () => {
  serve(startedSettings);
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(announceBox()).toBeChecked();
  fireEvent.click(announceBox()!);
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  // Announce decides the overview listing, never who gets in: no "people will lose
  // access" question, although the round has started and people are affected.
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'invite_only', announce: false});
});

test('a tick made before the answer went back to anyone is not sent', async () => {
  serve({...settings, accessChange: {roundStarted: false, peopleAffected: false}});
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  fireEvent.click(announceBox()!);
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-anyone']!}));
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: false, gatingType: null, announce: false});
});

test('an open consultation that becomes restricted is announced only by a tick on the page', async () => {
  // A value stored while the consultation was open (an older write) is not an answer the
  // organizer gave on this page: the box starts unticked and the Save says so.
  serve({
    ...settings, conversation: {...settings.conversation, announce: true},
    accessChange: {roundStarted: false, peopleAffected: false},
  });
  const sent = recordPuts();
  renderPage('access');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('radio', {name: testMessages['admin-access-admission-invited']!}));
  expect(announceBox()).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({gated: true, gatingType: 'invite_only', announce: false});
});

test('a moderator and a practice item are shown no Announce control', async () => {
  // A moderator cannot save; the server refuses their PUT.
  serve({...startedSettings, capabilities: {edit: false, switchDemo: false}});
  const first = renderPage('access');
  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.getByText(testMessages['admin-access-admission-invited']!)).toBeVisible();
  expect(announceBox()).toBeNull();
  expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
  first.unmount();

  // A practice item is never gated; the server stores its fixed answers whatever is sent.
  serve({...settings, conversation: {...settings.conversation, accessPolicy: 'demo', announce: true}});
  renderPage('access');
  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(announceBox()).toBeNull();
});

test('Basics shows no Announce control and hands the stored answer back', async () => {
  serve(startedSettings);
  const sent = recordPuts();
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(announceBox()).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({announce: true});
});

const CHANNELS_URL = new URL(
  '/api/v1/admin/conversations/7/reminder-channels', globalThis.location.origin,
).toString();

test('choosing the reminder channels on Basics sends only the reminder-channels request', async () => {
  // Owner Q161, Q162: the organizer chooses per consultation; the default is wiki-mail only.
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts();
  const channels: Record<string, unknown>[] = [];
  server.use(http.put(CHANNELS_URL, async ({request}) => {
    const payload = await request.json() as {channels: 'email' | 'talk' | 'both'};
    channels.push(payload);
    return HttpResponse.json({data: {changed: true, settings: {
      ...settings, conversation: {...settings.conversation, reminderChannels: payload.channels},
    }}});
  }));
  renderPage('basics');

  const group = await screen.findByRole('group', {name: testMessages['admin-settings-reminders-legend']!},
    {timeout: 10_000});
  const radios = within(group).getAllByRole('radio');
  expect(radios.map((radio) => (radio as HTMLInputElement).value)).toEqual(['email', 'talk', 'both']);
  expect(radios[0]).toBeChecked();
  fireEvent.click(radios[2]!);
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(channels).toEqual([{channels: 'both'}]));
  await waitFor(() => expect(within(group).getAllByRole('radio')[2]).toBeChecked());
  expect(settingsPuts).toHaveLength(0);
  expect(policy).toHaveLength(0);
});

test('a moderator gets no reminder-channel radios', async () => {
  recordPolicyPuts();
  serve({...settings, capabilities: {edit: false, switchDemo: false},
    conversation: {...settings.conversation, reminderChannels: 'talk'}});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Moderation settings', level: 2}, {timeout: 10_000});
  expect(screen.queryByRole('group', {name: testMessages['admin-settings-reminders-legend']!}))
    .toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
});

const NEW_STATEMENTS_URL = new URL(
  '/api/v1/admin/conversations/7/new-statements', globalThis.location.origin,
).toString();

test('closing new statements on Basics sends only the new-statements request', async () => {
  // #304 part a: a hand switch in the Moderation settings section, saved by the one Save.
  const policy = recordPolicyPuts();
  serve(settings);
  const settingsPuts = recordPuts();
  const sent: Record<string, unknown>[] = [];
  server.use(http.put(NEW_STATEMENTS_URL, async ({request}) => {
    const payload = await request.json() as {closed: boolean};
    sent.push(payload);
    return HttpResponse.json({data: {changed: true, settings: {
      ...settings, conversation: {...settings.conversation, newStatementsClosed: payload.closed},
    }}});
  }));
  renderPage('basics');

  const box = await screen.findByRole('checkbox', {name: testMessages['stmts-new-closed-label']!},
    {timeout: 10_000});
  expect(box).not.toBeChecked();
  fireEvent.click(box);
  fireEvent.click(screen.getByRole('button', {name: testMessages['admin-save']!}));

  await waitFor(() => expect(sent).toEqual([{closed: true}]));
  await waitFor(() => expect(screen.getByRole('checkbox',
    {name: testMessages['stmts-new-closed-label']!})).toBeChecked());
  expect(settingsPuts).toHaveLength(0);
  expect(policy).toHaveLength(0);
});

test('a moderator reads whether new statements are closed as text, with no checkbox', async () => {
  recordPolicyPuts();
  serve({...settings, capabilities: {edit: false, switchDemo: false},
    conversation: {...settings.conversation, newStatementsClosed: true}});
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Moderation settings', level: 2}, {timeout: 10_000});
  expect(screen.queryByRole('checkbox', {name: testMessages['stmts-new-closed-label']!})).toBeNull();
  expect(screen.getByText(testMessages['stmts-new-closed-label']!)).toBeVisible();
});

test('the short title is saved with Basics (#688)', async () => {
  serve({...settings, conversation: {...settings.conversation, shortTitle: 'old words'}});
  const sent = recordPuts();
  renderPage('basics');

  const field = await screen.findByLabelText('Short title', {}, {timeout: 10_000});
  expect(field).toHaveValue('old words');
  expect(field).toHaveAttribute('maxLength', '40');
  fireEvent.change(field, {target: {value: 'blocking users'}});
  fireEvent.click(screen.getByRole('button', {name: 'Save'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({shortTitle: 'blocking users', title: 'Community strategy'});
});

test('a started practice item offers a site admin a real duplicate instead (#408)', async () => {
  serve({
    ...settings, conversation: {...settings.conversation, accessPolicy: 'demo'},
    capabilities: {edit: true, switchDemo: false, duplicate: true},
    accessChange: {roundStarted: true, peopleAffected: true},
  });
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.getByRole('link', {name: testMessages['admin-duplicate-as-real']!}))
    .toHaveAttribute('href', '/site-admin?duplicate=7&real=1');
});

test('the duplicate offer is not shown before the round starts or to an organizer', async () => {
  serve({
    ...settings, conversation: {...settings.conversation, accessPolicy: 'demo'},
    capabilities: {edit: true, switchDemo: false},
    accessChange: {roundStarted: true, peopleAffected: true},
  });
  renderPage('basics');

  await screen.findByRole('heading', {name: 'Settings', level: 1}, {timeout: 10_000});
  expect(screen.queryByRole('link', {name: testMessages['admin-duplicate-as-real']!})).toBeNull();
});
