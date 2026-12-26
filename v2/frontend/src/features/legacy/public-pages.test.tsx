import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

function renderRoute(route: string) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[route]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('renders the entry fork with the legacy shell and card contract', async () => {
  renderRoute('/app/parity/fork');

  expect(await screen.findByRole('heading', {name: 'Where the community finds structure in its opinions.'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Proto'})).toHaveClass('header-logo');
  expect(screen.getByRole('link', {name: /Try out the platform/})).toHaveClass('fork-card--demo');
  expect(screen.getByRole('link', {name: /Participate in open consultations/})).toHaveClass('fork-card--real');
  expect(screen.getByRole('link', {name: /Open an issue/})).toHaveAttribute('target', '_blank');
  const footer = within(screen.getByRole('contentinfo'));
  expect(footer.getByRole('link', {name: 'About Proto on Meta-Wiki'})).toHaveAttribute('href', 'https://meta.wikimedia.org/wiki/Proto');
  expect(footer.getByRole('link', {name: /^CC0/})).toHaveAttribute('href', 'https://creativecommons.org/publicdomain/zero/1.0/');
  expect(footer.getByText('Version test-version')).toHaveAttribute('title', 'The code revision running on this site');
  expect(document.querySelector('link[data-react-legacy-styles]')).toBeNull();
});

test('the mobile header disclosure controls the account menu', async () => {
  renderRoute('/');
  const toggle = await screen.findByRole('button', {name: 'Menu'});
  const menu = document.getElementById(toggle.getAttribute('aria-controls')!)!;
  expect(menu.querySelector('.header-identity')).not.toBeNull();
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

test('renders server-projected developer login shortcuts without environment logic', async () => {
  server.use(http.get(
    new URL('/api/v1/session', globalThis.location.origin).toString(),
    () => HttpResponse.json({data: {
      state: 'anonymous',
      user: null,
      capabilities: {administerSite: false},
      csrfToken: 'test-csrf-token',
      developerLogins: [
        {username: 'dev-user-1', href: '/dev/login/dev-user-1'},
        {username: 'dev-user-2', href: '/dev/login/dev-user-2'},
      ],
      gitVersion: 'test-version',
      locales: {current: 'en', available: [{code: 'en', name: 'English'}]},
      links: {login: '/login', logout: '/logout'},
    }}),
  ));

  renderRoute('/app/parity/fork');

  expect(await screen.findByTitle('Log in as dev-user-1')).toHaveAttribute(
    'href', '/dev/login/dev-user-1',
  );
  expect(screen.getByTitle('Log in as dev-user-2')).toBeVisible();
  // The header's own login link brings the visitor back here afterwards (#432).
  expect(screen.getByRole('link', {name: 'log in'})).toHaveAttribute(
    'href', '/login?next=%2Fapp%2Fparity%2Ffork',
  );
});

test('the entry page links to the statement-writing guide, in the same tab', async () => {
  renderAsQqx();
  renderRoute('/app/parity/fork');

  // Catches the guide being reachable only from inside the statement box again (#678), and
  // the link gaining a new tab or its own copy of the guide's title.
  const link = await screen.findByRole('link', {name: '(guidance-statement-heading)'});
  expect(link).toHaveAttribute('href', '/help/statements');
  expect(link).not.toHaveAttribute('target');
});

test('the help index links to both guides and the public example report', async () => {
  renderRoute('/help');
  await screen.findByRole('heading', {name: 'Help'});
  const index = within(screen.getByRole('main'));
  for (const [label, slug] of [['Writing good statements', 'statements'], ['Writing good arguments', 'arguments']] as const) {
    expect(index.getByRole('link', {name: label})).toHaveAttribute('href', '/help/' + slug);
  }
  fireEvent.click(screen.getByRole('link', {name: 'Reading the report'}));
  expect(await screen.findByRole('heading', {name: /fictional consultation/})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Help'})).toHaveAttribute('href', '/help');
});

test.each(['participation', 'phases', 'organizing', 'moderating'])('help topic %s is translatable', async topic => {
  renderAsQqx();
  renderRoute('/help/' + topic);
  expect(await screen.findByRole('heading', {name: `(guidance-help-${topic})`})).toBeVisible();
  expect(screen.getByText(`(guidance-help-${topic}-1)`)).toBeVisible();
});

test('renders the complete statement-writing guide', async () => {
  renderRoute('/app/parity/help/statements');

  expect(await screen.findByRole('heading', {name: 'Writing good statements'})).toBeVisible();
  expect(screen.getByText('statement guide').closest('.header-crumb')).toHaveClass('header-crumb');
  expect(screen.getByText('Make one claim.')).toBeVisible();
  expect(screen.getByRole('heading', {name: 'When to pass'})).toBeVisible();
});

test('renders the complete argument-writing guide', async () => {
  renderRoute('/app/parity/help/arguments');

  expect(await screen.findByRole('heading', {name: 'Writing good arguments'})).toBeVisible();
  expect(screen.getByText('argument guide').closest('.header-crumb')).toHaveClass('header-crumb');
  expect(screen.getByText('Choose a side.')).toBeVisible();
  expect(screen.getByRole('heading', {name: 'How moderators review arguments'})).toBeVisible();
});

test.each(['statement', 'argument'])('the %s writing guide uses catalogue text throughout', async topic => {
  renderAsQqx();
  renderRoute(`/help/${topic}s`);
  expect(await screen.findByRole('heading', {name: `(guidance-${topic}-heading)`})).toBeVisible();
  expect(document.title).toBe(`(guidance-${topic}-doc-title) - Proto`);
  expect(screen.getByText(`(guidance-${topic}-crumb)`)).toBeVisible();
  expect(untranslatedCopy([screen.getByRole('main')], [])).toEqual([]);
});

test('the argument guide explains the phase in catalogue messages', async () => {
  renderAsQqx();
  renderRoute('/app/parity/help/arguments');

  // Catches the explanation of how the phase works (#262 part a) going missing, or being
  // written into the page as English the catalogue cannot translate.
  expect(await screen.findByRole('heading', {name: '(guidance-argument-how-heading)'})).toBeVisible();
  for (const key of ['featured', 'one-each', 'prioritise']) {
    expect(screen.getByText(`(guidance-argument-how-${key})`)).toBeVisible();
  }
});

test('the language switcher offers the enabled languages by their own names', async () => {
  server.use(http.get(
    new URL('/api/v1/session', globalThis.location.origin).toString(),
    () => HttpResponse.json({data: {
      state: 'anonymous',
      user: null,
      capabilities: {administerSite: false},
      csrfToken: 'test-csrf-token',
      developerLogins: [],
      gitVersion: 'test-version',
      locales: {current: 'en', available: [
        {code: 'en', name: 'English'},
        {code: 'nl', name: 'Nederlands'},
      ]},
      links: {login: '/login', logout: '/logout'},
    }}),
  ));

  renderRoute('/app/parity/fork');

  // Autonyms, never translated: someone looking for Dutch scans for "Nederlands".
  const select = await screen.findByRole('combobox', {name: 'Language'});
  const options = Array.from(select.querySelectorAll('option'));
  expect(options).toHaveLength(2);
  expect(options.map(o => o.textContent)).toEqual(['English', 'Nederlands']);
  // Each option carries its language code as the value.
  expect(options[0]!.value).toBe('en');
  expect(options[1]!.value).toBe('nl');
  // Options carry the lang attribute for script selection.
  expect(options[0]!.getAttribute('lang')).toBe('en');
  expect(options[1]!.getAttribute('lang')).toBe('nl');
  // The active language is selected.
  expect(options[0]!.selected).toBe(true);
  expect(options[1]!.selected).toBe(false);
});

test.each([
  ['/help/statements', '.statement-card', '.statement-text'],
  ['/help/arguments', '.at-panel', '.at-stmt'],
])('the example on %s shows a real card with no interactive controls', async (route, selector, text) => {
  renderRoute(route);
  const statement = await screen.findByText('Cats make better apartment pets than dogs.', {selector: text});
  const card = statement.closest(selector)!;
  expect(card).toBeVisible();
  expect(card.querySelector('button, a, form, input, textarea, summary, [tabindex], [role="button"], [data-can-vote]')).toBeNull();
  if (route === '/help/arguments') {
    expect(card.querySelectorAll('.at-col--for .argument-card[data-side="pro"]')).toHaveLength(2);
    expect(card.querySelectorAll('.at-col--against .argument-card[data-side="con"]')).toHaveLength(1);
    expect(card.querySelector('.at-col--against .argument-text')).toHaveTextContent('Walking a dog');
  }
});

test('the entry page links to an illustrated report and a separate real case study', async () => {
  renderRoute('/');
  fireEvent.click(await screen.findByRole('link', {name: 'Reading the report'}));
  const table = await screen.findByRole('table', {name: /same 100 people/});
  const training = within(table).getByRole('row', {name: /Require training/});
  expect(within(training).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['45%', '35%']);
  expect(screen.getByText(/10 percentage points/)).toHaveTextContent('cannot tell us why');
  expect(screen.getByRole('heading', {name: /vTaiwan/})).toBeVisible();
  expect(screen.getByText(/Passenger safety/)).toBeVisible();
});
