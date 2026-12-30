import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {AdminCatalogPage} from './admin-catalog-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {adminCatalogFixture, dashboardFixture, testMessages} from '../../test/handlers';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

// Runs when the page first asks for the editor's code.
const editorLoaded = vi.hoisted(() => vi.fn());
vi.mock('./markdown-text-editor', async (importOriginal) => {
  editorLoaded();
  return importOriginal();
});

type Row = components['schemas']['AdminCatalog']['conversations'][number];

const CATALOG_URL = new URL('/api/v1/admin', globalThis.location.origin).toString();

function row(id: number, overrides: Partial<Row> = {}): Row {
  return {
    dashboard: dashboardFixture, labels: [], automaticLabels: {phases: [], sizes: null},
    id, slug: `consultation-${id}`, title: `Consultation ${id}`,
    accessPolicy: 'public', gatingType: null, status: 'active', createdAt: '2026-08-01T10:00:00Z',
    links: {participant: `/c/consultation-${id}`, manage: `/admin/conversations/${id}`},
    ...overrides,
  };
}

/** One of every status the dashboard has to tell apart, plus one practice item. */
const mixed = [
  row(1),
  row(2, {status: 'paused'}),
  row(3, {status: 'closed'}),
  row(4, {status: 'archived'}),
  row(5, {accessPolicy: 'demo', status: 'active'}),
];

function serve(conversations: Row[]) {
  const fixture = adminCatalogFixture();
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({data: {...fixture, conversations}})));
}

/** `locale` is left to the provider by default so that `renderAsQqx()` can take effect. */
function renderPage(locale: 'en' | 'provider' = 'en') {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/admin']}>
        <Suspense fallback={null}>
          <MessageProvider {...(locale === 'provider' ? {} : {locale})}><AdminCatalogPage csrfToken="test-csrf-token" /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** Opens the folded "Site admins" section, as a site admin does before granting or removing. */
function openSiteAdmins() {
  const heading = screen.getByRole('heading', {name: 'Site admins', level: 2});
  const fold = heading.closest('details')!;
  if (!fold.open) fireEvent.click(heading.closest('summary')!);
  return fold;
}

/** The consultations table, as opposed to the site-admin one below it. */
function conversationsTable() {
  return screen.getAllByRole('table')[0]!;
}

test('the page is the site admin dashboard, with the columns it decides on', async () => {
  serve(mixed);
  renderPage();

  expect(await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1}))
    .toBeVisible();
  expect(document.title).toContain('Site admin dashboard');
  expect(screen.getByRole('navigation', {name: 'Admin breadcrumb'}))
    .toHaveTextContent('Site admin dashboard');
  // The heading above the table names it, and is the only copy of those words, so a
  // screen reader does not hear them twice.
  expect(screen.getByRole('table', {name: 'All consultations'})).toBe(conversationsTable());
  expect(screen.getAllByText('All consultations')).toHaveLength(1);
  // At 320px the table is wider than the screen; it scrolls in its own box, not the page.
  expect(conversationsTable().parentElement).toHaveClass('admin-table-wrap');

  const table = conversationsTable();
  // Title · Access · Status · links. The slug is not a column: it is in the link.
  expect(within(table).getAllByRole('columnheader').map((cell) => cell.textContent))
    .toEqual(['Title', 'Access', 'Status', 'Actions']);
  expect(within(table).queryByRole('columnheader', {name: 'Slug'})).toBeNull();

  // Three main rows: the archived one is not among them, and neither is the practice one.
  const rows = within(table).getAllByRole('row').slice(1);
  expect(rows.map((item) => item.querySelector('td a')?.textContent))
    .toEqual(['Consultation 1', 'Consultation 2', 'Consultation 3']);
});

test('each status says the server’s word, archived included', async () => {
  serve(mixed);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const table = conversationsTable();
  expect(within(screen.getByText('Practice Environment', {selector: 'summary'}).closest('details')!)
    .getByRole('row', {name: /Consultation 5/})).toHaveTextContent('Active');
  expect(within(screen.getByText('Other', {selector: 'summary'}).closest('details')!)
    .getByRole('row', {name: /Consultation 4/})).toHaveTextContent('Archived');
  // The closed consultation is closed, and not called archived.
  const closed = within(table).getByRole('row', {name: /Consultation 3/});
  expect(closed).toHaveTextContent('Closed');
  expect(closed).not.toHaveTextContent('Archived');
  // Statuses are plain words in their cell: no badge, no box, no colour of their own.
  for (const word of ['Active', 'Paused', 'Closed']) {
    const cell = within(table).getByRole('cell', {name: word});
    expect(cell.children).toHaveLength(0);
    expect(cell.className).toBe('');
  }
  // A group's count stands in brackets beside its name, so it does not read as part of it (owner, 2026-10-09).
  expect(screen.getByText('Practice Environment', {selector: 'summary'}).querySelector('.admin-count'))
    .toHaveTextContent(/^\(1\)$/);
});

test('the practice item and the archived one sit in collapsed groups, not in the table', async () => {
  serve(mixed);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const practice = screen.getByText('Practice Environment', {selector: 'summary'}).closest('details')!;
  const other = screen.getByText('Other', {selector: 'summary'}).closest('details')!;
  expect(practice).not.toHaveAttribute('open');
  expect(other).not.toHaveAttribute('open');
  // A practice item is never listed as a consultation.
  const table = conversationsTable();
  expect(within(table).queryByText('Consultation 5')).toBeNull();
  // Closed by default, so the rows are in the document but not on screen until it is opened.
  expect(within(practice).getByText('Consultation 5')).toBeInTheDocument();
  expect(within(other).getByText('Consultation 4')).toBeInTheDocument();
  expect(within(practice).getByText('Consultation 5')).not.toBeVisible();
  fireEvent.click(within(practice).getByText('Practice Environment', {selector: 'summary'}));
  expect(within(practice).getByText('Consultation 5')).toBeVisible();
  // Each group's table names its columns the way the main table does, so a cell in it has
  // a column name too.
  for (const group of [practice, other]) {
    expect(within(group).getAllByRole('columnheader').map((cell) => cell.textContent))
      .toEqual(['Title', 'Access', 'Status', 'Actions']);
  }
});

test('a practice item that is also archived goes under the Practice Environment', async () => {
  // Which space an item sits in decides where it is listed, not how far it got (#472).
  serve([row(5, {accessPolicy: 'demo', status: 'archived'})]);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  expect(screen.getByText('Practice Environment', {selector: 'summary'})).toBeVisible();
  expect(screen.queryByText('Other', {selector: 'summary'})).toBeNull();
});

test('with neither a practice item nor an archived one there is no group at all', async () => {
  serve([row(1), row(2, {status: 'paused'})]);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  // The folded forms (New consultation, Site admins) are not groups of consultations.
  expect(document.querySelectorAll('details.admin-group')).toHaveLength(0);
});

test('a title opens the participant view and "manage" the console, on one request', async () => {
  // "Exactly one request on render" counts GET /api/v1/admin and nothing else: the page is
  // presentation, so it fetches what it draws and asks for nothing more.
  let catalogRequests = 0;
  server.use(http.get(CATALOG_URL, () => {
    catalogRequests += 1;
    return HttpResponse.json({data: adminCatalogFixture()});
  }));
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});

  expect(screen.getByRole('link', {name: 'Community strategy'}))
    .toHaveAttribute('href', '/c/community-strategy');
  expect(screen.getByRole('link', {name: 'Manage'}))
    .toHaveAttribute('href', '/admin/conversations/7');
  expect(screen.getByRole('link', {name: 'Settings'}))
    .toHaveAttribute('href', '/admin/conversations/7/settings');
  expect(catalogRequests).toBe(1);
});

test('granting site admin posts the username and says so when nobody has signed in', async () => {
  const sent: unknown[] = [];
  server.use(http.post(
    new URL('/api/v1/admin/global-admin-grants', globalThis.location.origin).toString(),
    async ({request}) => {
      const body = await request.json() as unknown;
      sent.push(body);
      return HttpResponse.json({data: {participantId: 23, username: 'Example editor', granted: true, changed: true, catalog: adminCatalogFixture(true)}}, {status: 201});
    },
  ));
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  openSiteAdmins();

  fireEvent.change(screen.getByLabelText('Wikimedia username'), {target: {value: 'Example editor'}});
  fireEvent.click(screen.getByRole('button', {name: 'Grant'}));

  await waitFor(() => expect(sent).toEqual([{username: 'Example editor'}]));
  await waitFor(() => expect(screen.getAllByText('Example editor').length).toBeGreaterThan(0));

  // The refusal for a name nobody has signed in with, worded as it always has been.
  server.use(http.post(
    new URL('/api/v1/admin/global-admin-grants', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {
      code: 'participant_not_found',
      message: 'That account must sign in once before it can be granted access.',
    }}, {status: 404}),
  ));
  fireEvent.change(screen.getByLabelText('Wikimedia username'), {target: {value: 'MissingEditor'}});
  fireEvent.click(screen.getByRole('button', {name: 'Grant'}));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'No account found for "MissingEditor". They must log in at least once first.',
  );
});

test('retiring a site admin puts granted:false', async () => {
  const sent: unknown[] = [];
  server.use(http.put(
    new URL('/api/v1/admin/global-admins/:participantId', globalThis.location.origin).toString(),
    async ({params, request}) => {
      const body = await request.json() as unknown;
      sent.push({participantId: Number(params.participantId), body});
      return HttpResponse.json({data: {participantId: Number(params.participantId), username: 'Example editor', granted: false, changed: true, catalog: adminCatalogFixture(false)}});
    },
  ));
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  openSiteAdmins();

  // The button carries whose role it removes after its visible word, so two rows' Removes
  // are told apart by name.
  fireEvent.click(screen.getByRole('button', {name: 'Remove — adminuser'}));
  await waitFor(() => expect(sent).toEqual([{participantId: 1, body: {granted: false}}]));
});

test('a 403 on the catalogue shows the boundary, not the page', async () => {
  // The boundary is the router's (`AdminAccessBoundary`), so this goes through the app.
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({
    error: {code: 'forbidden', message: 'You do not have access to this resource.'},
  }, {status: 403})));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('heading', {name: 'Not allowed', level: 1})).toBeVisible();
  expect(screen.queryByRole('heading', {name: 'Site admin dashboard'})).toBeNull();
});

test('dashboard details show the phase, snapshot counts, organizers, last action and code usage', async () => {
  serve([row(1, {
    automaticLabels: {phases: [], sizes: {
      participants: 10, responses: 50, statements: null, takenAt: '2026-09-04T12:00:00Z',
    }},
    dashboard: {...dashboardFixture, phases: ['featured_selection'], joined: 18,
      respondents: 14, responses: 55, organizers: ['Alice', 'Bob'], lastActionDate: '2026-09-03',
      codeUse: {issued: 16, used: 12, accepted: 23, invalid: 4}},
  })]);
  renderPage();
  const item = await screen.findByRole('row', {name: /Consultation 1/});
  expect(item).toHaveTextContent(testMessages['phase-label-featured_selection']!);
  expect(item).toHaveTextContent('18 joined · 14 responded · 55 responses');
  expect(item).toHaveTextContent('Organizers: Alice, Bob');
  expect(item).toHaveTextContent('12 of 16 codes used');
  expect(item).toHaveTextContent('Since counting began: 23 accepted, 4 invalid');
  expect(item.querySelector('time')).toHaveAttribute('datetime', '2026-09-03');
  expect(item.querySelector('time')).not.toHaveAttribute('title');
  expect(item.closest('.admin-page')).not.toHaveTextContent('Also coming:');
});

test('following sorts first in the group and hiding can be reversed', async () => {
  const requests: string[] = [];
  const first = row(1);
  const second = row(2);
  serve([first, second]);
  server.use(http.put(`${CATALOG_URL}/conversations/2/listing`, async ({request}) => {
    const {listing} = await request.json() as {listing: components['schemas']['DashboardListing']};
    requests.push(listing);
    return HttpResponse.json({data: {...adminCatalogFixture(), conversations: [first,
      {...second, dashboard: {...second.dashboard, listing}}]}});
  }));
  renderPage();
  fireEvent.click(await screen.findByRole('button', {name: 'Follow — Consultation 2'}));
  await screen.findByRole('button', {name: 'Unfollow — Consultation 2'});
  expect(within(conversationsTable()).getAllByRole('row')[1]).toHaveTextContent('Consultation 2');
  fireEvent.click(screen.getByRole('button', {name: 'Hide — Consultation 2'}));
  fireEvent.click(await screen.findByText('Hidden by me', {selector: 'summary'}));
  expect(within(conversationsTable()).queryByText('Consultation 2')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Restore — Consultation 2'}));
  await waitFor(() => expect(within(conversationsTable()).getAllByRole('row')[2]).toHaveTextContent('Consultation 2'));
  expect(requests).toEqual(['following', 'hidden', 'normal']);
});

test('under a key-id catalogue the dashboard is all keys and data', async () => {
  renderAsQqx();
  serve([row(1)]);
  const {container} = renderPage('provider');
  await screen.findByRole('heading', {name: '(admin-site-dashboard)', level: 1});

  // Scoped to the page's own content: the console frame carries its own top bar, sidebar
  // and footer licence line, which are not this page's copy.
  const page = container.querySelector('.admin-page')!;
  expect(untranslatedCopy([page], [
    // The fixture's own words: participant data is never keyed.
    'Consultation 1', 'consultation-1', 'Config admin', 'adminuser', '— adminuser', 'Full consultation',
  ])).toEqual([]);
});
test('the dashboard sits in the console frame, with no consultation sections in it', async () => {
  serve([row(1)]);
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );

  expect(await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1})).toBeVisible();
  // The console's frame and page, not the participant site's header and container.
  const main = screen.getByRole('main');
  expect(main).toHaveClass('admin-shell__main');
  expect(main.querySelector(':scope > .admin-page > h1')).toHaveTextContent('Site admin dashboard');
  expect(document.querySelector('.site-header, .container')).toBeNull();
  // One crumb: the page itself.
  expect(within(screen.getByRole('navigation', {name: 'Admin breadcrumb'})).getAllByRole('listitem')
    .map((item) => item.textContent)).toEqual(['Site admin dashboard']);
  // A site-level page is about no consultation, so the sidebar lists none of its sections.
  const side = screen.getByRole('navigation', {name: 'Admin sections'});
  for (const name of ['Overview', 'Settings', 'Moderation', 'Content']) {
    expect(within(side).queryByRole('link', {name})).toBeNull();
  }
  expect(within(side).queryByRole('button', {name: 'Sections'})).toBeNull();
  // The participant side of a site-level page is the list of consultations.
  expect(screen.getByRole('link', {name: 'Participant'})).toHaveAttribute('href', '/consultations');
});

test('New consultation is folded behind its heading until opened, and stays open', async () => {
  serve(mixed);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const heading = screen.getByRole('heading', {name: 'New consultation', level: 2});
  const fold = heading.closest('details')!;
  expect(fold).not.toHaveAttribute('open');
  expect(within(fold).getByRole('button', {name: 'Create consultation'})).not.toBeVisible();
  // The list must not wait for the text editors: they load once the form is opened.
  expect(editorLoaded).not.toHaveBeenCalled();
  expect(within(fold).queryByText('Introduction (Markdown, optional)')).toBeNull();
  fireEvent.click(heading.closest('summary')!);
  expect(fold).toHaveAttribute('open');
  expect(within(fold).getByRole('button', {name: 'Create consultation'})).toBeVisible();
  // The other fields stay in view while the editors load.
  expect(within(fold).getByLabelText('Title')).toBeVisible();
  await waitFor(() => expect(within(fold).getAllByRole('tablist')).toHaveLength(2));
  expect(editorLoaded).toHaveBeenCalled();
});

test('Site admins is one folded section: the list, then the Grant field, under one heading', async () => {
  serve(mixed);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const heading = screen.getByRole('heading', {name: 'Site admins', level: 2});
  const fold = heading.closest('details')!;
  // Folded by default, with the count in brackets beside the heading, outside its name.
  expect(fold).not.toHaveAttribute('open');
  expect(heading.closest('summary')!.querySelector('.admin-count')).toHaveTextContent(/^\(2\)$/);
  expect(within(fold).getByRole('button', {name: 'Grant'})).not.toBeVisible();
  // No second heading for the grant form.
  expect(screen.queryByRole('heading', {name: 'Grant site admin'})).toBeNull();

  fireEvent.click(heading.closest('summary')!);
  expect(fold).toHaveAttribute('open');
  expect(within(fold).getByLabelText('Wikimedia username')).toBeVisible();
  expect(within(fold).getByRole('button', {name: 'Grant'})).toBeVisible();
  expect(within(fold).getByRole('button', {name: 'Remove — adminuser'})).toBeVisible();
  // The list comes first, then the field.
  const list = within(fold).getByRole('list');
  expect(list.compareDocumentPosition(within(fold).getByLabelText('Wikimedia username'))
    & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  // It stays open after a refusal at the field, so the refusal stays in view.
  server.use(http.post(
    new URL('/api/v1/admin/global-admin-grants', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'participant_not_found', message: 'x'}}, {status: 404}),
  ));
  fireEvent.change(within(fold).getByLabelText('Wikimedia username'), {target: {value: 'Nobody'}});
  fireEvent.click(within(fold).getByRole('button', {name: 'Grant'}));
  expect(await within(fold).findByRole('alert')).toBeVisible();
  expect(fold).toHaveAttribute('open');
});

test('a site admin set in the server configuration is listed with a note and no Remove', async () => {
  serve(mixed);
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const fold = openSiteAdmins();
  const rows = within(within(fold).getByRole('list')).getAllByRole('listitem');
  expect(rows.map((item) => item.textContent)).toEqual([
    'Config admin · set in the server configuration',
    'adminuserRemove — adminuser',
  ]);
  // Configured on the server: the app cannot take it away, so there is nothing to press.
  expect(within(rows[0]!).queryByRole('button')).toBeNull();
  expect(within(rows[0]!).getByText(/set in the server configuration/)).toHaveClass('admin-row__suffix');
  // Granted in the app: Remove, named for whose role it removes.
  expect(within(rows[1]!).getByRole('button', {name: 'Remove — adminuser'})).toBeVisible();
});

test('with no site admin of either kind the section says so, and still offers Grant', async () => {
  const fixture = adminCatalogFixture();
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({data: {...fixture, configuredAdmins: [], globalAdmins: []}})));
  renderPage();

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const fold = openSiteAdmins();
  expect(within(fold).getByText('No site admins yet.')).toBeVisible();
  expect(within(fold).getByRole('button', {name: 'Grant'})).toBeVisible();
});

test('your own row offers no Remove; the row of another site admin does', async () => {
  // Owner, 2026-10-09: a site admin cannot remove their own site admin access. Which row is
  // yours is the server's `self` flag (matched by participant id), never the session's
  // username, which may differ from the row's Wikimedia username.
  const fixture = adminCatalogFixture(true, 1);
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({data: {...fixture, configuredAdmins: []}})));
  renderPage('en');

  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  const fold = openSiteAdmins();
  const rows = within(within(fold).getByRole('list')).getAllByRole('listitem');
  expect(rows.map((item) => item.textContent)).toEqual([
    'adminuser',
    'Example editorRemove — Example editor',
  ]);
  expect(within(rows[0]!).queryByRole('button')).toBeNull();
  expect(within(rows[1]!).getByRole('button', {name: 'Remove — Example editor'})).toBeVisible();
});

/** Each refusal of a site admin change says the console's own keyed words, not the server's
 *  English (served here as a placeholder so the difference shows). */
const PUT_URL = new URL('/api/v1/admin/global-admins/:participantId', globalThis.location.origin).toString();
const GRANT_URL = new URL('/api/v1/admin/global-admin-grants', globalThis.location.origin).toString();

test.each([
  ['own_site_admin_protected', 'You cannot remove your own site admin access.'],
  ['configured_site_admin_protected', 'This site admin is set in the server configuration and cannot be removed here.'],
])('a 409 %s on Remove is said in keyed words', async (code, text) => {
  server.use(http.put(PUT_URL, () => HttpResponse.json(
    {error: {code, message: 'server text'}}, {status: 409},
  )));
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  openSiteAdmins();

  fireEvent.click(screen.getByRole('button', {name: 'Remove — adminuser'}));

  const toast = (await screen.findByText(text)).closest('.toast');
  expect(toast).toHaveClass('toast--error');
  expect(screen.queryByText('server text')).toBeNull();
});

test('a 409 already_configured_site_admin on Grant is said at the field in keyed words', async () => {
  server.use(http.post(GRANT_URL, () => HttpResponse.json(
    {error: {code: 'already_configured_site_admin', message: 'server text'}}, {status: 409},
  )));
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
  openSiteAdmins();

  fireEvent.change(screen.getByLabelText('Wikimedia username'), {target: {value: 'Config admin'}});
  fireEvent.click(screen.getByRole('button', {name: 'Grant'}));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This person is already a site admin through the server configuration.',
  );
  expect(screen.getByLabelText('Wikimedia username')).toHaveValue('Config admin');
});

test('the Access column names the kind of restriction from the gating type', async () => {
  // Structural: which message each row shows, read as keys, never as words.
  renderAsQqx();
  serve([
    row(1),
    row(2, {accessPolicy: 'invite_only', gatingType: 'invite_only'}),
    row(3, {accessPolicy: 'invite_only', gatingType: 'voucher'}),
    row(4, {accessPolicy: 'invite_only', gatingType: 'wiki_based'}),
    // No gating type beside the gated policy: the access-policy words stay.
    row(6, {accessPolicy: 'invite_only', gatingType: null}),
  ]);
  renderPage('provider');
  await screen.findByRole('heading', {name: '(admin-site-dashboard)', level: 1});

  const rows = within(conversationsTable()).getAllByRole('row').slice(1);
  expect(rows.map((item) => item.querySelectorAll('td')[1]?.textContent)).toEqual([
    '(admin-common-policy-open)',
    '(admin-access-admission-invited)',
    '(admin-access-admission-voucher)',
    '(admin-access-admission-wiki)',
    '(admin-common-policy-invited)',
  ]);
});

test('Duplicate asks before it replaces a form with something in it', async () => {
  serve([row(7, {title: 'Community strategy'})]);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  try {
    renderPage();
    await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});
    const duplicate = () => fireEvent.click(within(conversationsTable()).getByRole('button', {name: /Duplicate/}));
    const copyTitle = testMessages['admin-duplicate-title']!.replace('$1', 'Community strategy');

    fireEvent.change(screen.getByLabelText('Title'), {target: {value: 'My own title'}});
    duplicate();
    expect(confirmation).toHaveBeenCalledOnce();
    expect(screen.getByLabelText('Title')).toHaveValue('My own title');

    confirmation.mockReturnValue(true);
    duplicate();
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue(copyTitle));

    // What Duplicate filled in is not someone's work: no question.
    confirmation.mockClear();
    duplicate();
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue(copyTitle));
    expect(confirmation).not.toHaveBeenCalled();
  } finally {
    confirmation.mockRestore();
  }
});

test('Duplicate fills New consultation from the source and sends what to copy (#408)', async () => {
  const sent: unknown[] = [];
  server.use(http.post(
    new URL('/api/v1/admin/conversations', globalThis.location.origin).toString(),
    async ({request}) => {
      sent.push(await request.json() as unknown);
      return HttpResponse.json({data: {
        conversation: {id: 8, slug: 'community-strategy-2', title: 'Community strategy'},
        links: {manage: '/admin/conversations/8', catalog: '/api/v1/admin'},
        duplicate: {sourceId: 7, seedStatements: {copied: 1, failed: 2}},
      }}, {status: 201});
    },
  ));
  serve([row(7, {title: 'Community strategy'})]);
  let catalogReads = 0;
  server.events.on('request:start', ({request}) => {
    if (request.method === 'GET' && request.url === CATALOG_URL) catalogReads += 1;
  });
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});

  fireEvent.click(within(conversationsTable()).getByRole('button', {name: /Duplicate/}));
  // Filled from the source's settings, the title marked as the copy; the slug is the site
  // admin's to give.
  const copyTitle = testMessages['admin-duplicate-title']!.replace('$1', 'Community strategy');
  expect(copyTitle).not.toBe('Community strategy');
  await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue(copyTitle));
  expect(screen.getByLabelText(/^Slug/)).toHaveValue('');
  // A choice of statements (None first, and chosen) and Roles; nothing that would change
  // the source.
  const choices = screen.getAllByRole('radio');
  expect(choices.map((item) => (item as HTMLInputElement).value)).toEqual(
    ['none', 'seeds', 'approved', 'featured']);
  expect(choices[0]).toBeChecked();
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  fireEvent.click(choices[2]!);
  fireEvent.change(screen.getByLabelText(/^Slug/), {target: {value: 'community-strategy-2'}});
  fireEvent.change(screen.getByLabelText('Polis conversation ID'), {target: {value: 'fresh-polis'}});
  const readsBefore = catalogReads;
  fireEvent.click(screen.getByRole('button', {name: 'Create consultation'}));

  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({
    slug: 'community-strategy-2', title: copyTitle, accessPolicy: 'public',
    duplicate: {sourceId: 7, seedStatements: 'approved', roles: false},
  });
  // Statements that did not make it are said at the form, with the way to the copy.
  const alert = await screen.findByRole('alert');
  expect(within(alert).getByRole('link')).toHaveAttribute('href', '/admin/conversations/8');
  // The copy exists, so the form is cleared: a second Create cannot send it again, and the
  // list is read again to show the new row.
  expect(screen.getByLabelText('Title')).toHaveValue('');
  expect(screen.queryAllByRole('radio')).toHaveLength(0);
  await waitFor(() => expect(catalogReads).toBeGreaterThan(readsBefore));
  server.events.removeAllListeners('request:start');
});

test('a source whose settings cannot be read is said at the form (#408)', async () => {
  server.use(http.get(
    new URL('/api/v1/admin/conversations/7/settings', globalThis.location.origin).toString(),
    () => HttpResponse.json({error: {code: 'internal_error', message: 'x'}}, {status: 500}),
  ));
  serve([row(7, {title: 'Community strategy'})]);
  renderPage();
  await screen.findByRole('heading', {name: 'Site admin dashboard', level: 1});

  fireEvent.click(within(conversationsTable()).getByRole('button', {name: /Duplicate/}));

  expect(await screen.findByRole('alert')).toBeInTheDocument();
  expect(screen.queryAllByRole('radio')).toHaveLength(0);
});

test('A portable round is previewed with private access and cannot set roles or access', async () => {
  const fixture = adminCatalogFixture();
  fixture.creation.mode = 'managed';
  fixture.wikiOptions = [{id: 'metawiki', approved: false}];
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({data: fixture})));
  renderPage();
  const heading = await screen.findByRole('heading', {name: 'New consultation'});
  fireEvent.click(heading.closest('summary')!);
  const input = screen.getByLabelText('Load configuration from a JSON file');
  const template = {
    slug: 'next', title: 'Next', introMarkdown: '', outroMarkdown: '', homeLanguage: 'fr',
    homeWiki: 'metawiki', phaseRoute: 'default_7', argumentTarget: 7,
    // Forty Python code points, but more than forty UTF-16 code units.
    round: {version: 1, shortTitle: '🌳'.repeat(40), recommendationTier: 'medium', seedStatements: [{text: 'One seed', meta: false}]},
  };
  function load(value: unknown) {
    fireEvent.change(input, {target: {files: [{size: 300, text: async () => JSON.stringify(value)}]}});
  }
  load({...template, accessPolicy: 'public'});
  expect(await screen.findByRole('alert')).toHaveTextContent('Check the file version');
  load(template);
  expect(await screen.findByText('One seed')).toBeVisible();
  expect(screen.getByLabelText('Home language code')).toHaveValue('fr');
  expect(screen.getByLabelText('Target number of arguments per featured statement')).toHaveValue(7);
  expect(screen.getByLabelText(testMessages['admin-label-access']!)).toHaveValue('invite_only');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('reviewing a request opens a private draft and assigning the requester is optional', async () => {
  const fixture = adminCatalogFixture();
  fixture.organizerRequests = [{
    id: 8, username: 'Editor', purpose: 'A private planning note', reason: null, status: 'pending', title: 'Town trees',
  }];
  server.use(http.get(CATALOG_URL, () => HttpResponse.json({data: fixture})));
  renderPage();
  const heading = await screen.findByRole('heading', {name: 'Consultation requests (1)'});
  fireEvent.click(heading.closest('summary')!);
  fireEvent.click(screen.getByRole('button', {name: 'Review and create — Town trees'}));
  expect(screen.getByLabelText('Title')).toHaveValue('Town trees');
  expect(screen.getByLabelText(testMessages['admin-label-access']!)).toHaveValue('invite_only');
  const role = screen.getByRole('checkbox', {name: 'Make Editor an organizer of this consultation'});
  expect(role).toBeChecked();
  fireEvent.click(role);
  expect(role).not.toBeChecked();
  expect(screen.queryByDisplayValue('A private planning note')).toBeNull();
});

/** What the shell's live region says. */
const announced = () => document.querySelector('.admin-shell__announcer[aria-live="polite"]')!;

test('hiding a consultation moves focus to the next row, then to the heading, and is announced', async () => {
  let rows = [row(1), row(2)];
  serve(rows);
  server.use(http.put(`${CATALOG_URL}/conversations/:id/listing`, ({params}) => {
    rows = rows.map((item) => item.id === Number(params.id)
      ? {...item, dashboard: {...item.dashboard, listing: 'hidden'}} : item);
    return HttpResponse.json({data: {...adminCatalogFixture(), conversations: rows}});
  }));
  renderPage();
  fireEvent.click(await screen.findByRole('button', {name: 'Hide — Consultation 1'}, {timeout: 10_000}));
  await waitFor(() => expect(screen.getByRole('button', {name: 'Labels — Consultation 2'})).toHaveFocus());
  expect(announced()).toHaveTextContent('Consultation 1');
  fireEvent.click(screen.getByRole('button', {name: 'Hide — Consultation 2'}));
  await waitFor(() => expect(document.getElementById('admin-convs-heading')).toHaveFocus());
});

type Request = NonNullable<components['schemas']['AdminCatalog']['organizerRequests']>[number];
const request = (id: number, title: string): Request => (
  {id, username: `Editor ${id}`, purpose: 'Notes', reason: null, status: 'pending', title});

/** Serves these requests and applies each review to them, as the server does. */
function serveRequests(initial: Request[]) {
  let rows = initial;
  const sent: unknown[] = [];
  server.use(
    http.get(CATALOG_URL, () => HttpResponse.json({data: {...adminCatalogFixture(), organizerRequests: rows}})),
    http.put(`${CATALOG_URL}/consultation-requests/:id`, async ({params, request: sentRequest}) => {
      const body = await sentRequest.json() as {action: string};
      sent.push(body);
      rows = body.action === 'block'
        ? rows.map((item) => item.id === Number(params.id) ? {...item, status: 'blocked'} : item)
        : rows.filter((item) => item.id !== Number(params.id));
      return HttpResponse.json({data: {status: 'declined', title: '', reason: null}});
    }),
  );
  return sent;
}

test('reviewing a request keeps the focus in the list and is announced', async () => {
  serveRequests([request(8, 'Town trees'), request(9, 'River paths')]);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(true);
  try {
    renderPage();
    fireEvent.click((await screen.findByText(/^Consultation requests/, {}, {timeout: 10_000})).closest('summary')!);
    fireEvent.click(screen.getAllByRole('button', {name: /^Decline request/})[0]!);
    await waitFor(() => expect(screen.getAllByRole('button', {name: /^Review and create/})).toHaveLength(1));
    expect(screen.getByRole('button', {name: /^Review and create/})).toHaveFocus();
    expect(announced()).toHaveTextContent('Town trees');

    // Blocking swaps the row's buttons for one; allowing requests again empties the list.
    fireEvent.click(screen.getByRole('button', {name: /^Decline and block/}));
    await waitFor(() => expect(screen.getByRole('button', {name: /^Allow new requests/})).toHaveFocus());
    fireEvent.click(screen.getByRole('button', {name: /^Allow new requests/}));
    await waitFor(() => expect(document.activeElement).toHaveTextContent('Editor 9'));
    expect(document.activeElement).not.toBe(document.body);
  } finally {
    confirmation.mockRestore();
  }
});

test('"Review and create" asks before it replaces a form with something in it', async () => {
  serveRequests([request(8, 'Town trees'), request(9, 'River paths')]);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  try {
    renderPage();
    fireEvent.click((await screen.findByText(/^Consultation requests/, {}, {timeout: 10_000})).closest('summary')!);
    const start = () => screen.getAllByRole('button', {name: /^Review and create/});
    const title = () => screen.getByLabelText('Title');
    // Nothing typed yet, or only what a request filled in: no question.
    fireEvent.click(start()[0]!);
    fireEvent.click(start()[1]!);
    expect(title()).toHaveValue('River paths');
    expect(confirmation).not.toHaveBeenCalled();

    fireEvent.change(title(), {target: {value: 'My own title'}});
    fireEvent.click(start()[0]!);
    expect(confirmation).toHaveBeenCalledOnce();
    expect(title()).toHaveValue('My own title');

    confirmation.mockReturnValue(true);
    fireEvent.click(start()[0]!);
    expect(title()).toHaveValue('Town trees');
  } finally {
    confirmation.mockRestore();
  }
});

test('each request control names its request, and declining asks first', async () => {
  const sent = serveRequests([request(8, 'Town trees'), request(9, 'River paths')]);
  const confirmation = vi.spyOn(globalThis, 'confirm').mockReturnValue(false);
  try {
    renderPage();
    fireEvent.click((await screen.findByText(/^Consultation requests/, {}, {timeout: 10_000})).closest('summary')!);
    const queue = within(document.getElementById('organizer-requests')!);
    for (const role of ['button', 'textbox'] as const) {
      const names = queue.getAllByRole(role).map((control) => control.getAttribute('aria-label'));
      expect(new Set(names).size).toBe(names.length);
      for (const name of names) expect(name).toMatch(/ — (Town trees|River paths)$/);
    }
    const decline = queue.getByRole('button', {name: 'Decline request — River paths'});
    fireEvent.click(decline);
    expect(confirmation).toHaveBeenCalledOnce();
    expect(sent).toEqual([]);
    confirmation.mockReturnValue(true);
    fireEvent.click(decline);
    await waitFor(() => expect(sent).toEqual([{action: 'decline', reason: ''}]));
  } finally {
    confirmation.mockRestore();
  }
});
