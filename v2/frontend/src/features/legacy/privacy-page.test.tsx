import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';

const url = (path: string) => new URL(path, globalThis.location.origin).toString();

function renderAt(path: string) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const LINK = testMessages['base-privacy-link']!;

function expectConductLink(section: HTMLElement) {
  const link = within(section).getByRole('link', {name: /^Universal Code of Conduct/});
  expect(link).toHaveAttribute('href', 'https://foundation.wikimedia.org/wiki/Special:MyLanguage/Policy:Universal_Code_of_Conduct');
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  expect(link).toHaveAccessibleName(`Universal Code of Conduct ${testMessages['common-opens-in-new-tab']}`);
}

test('the privacy page renders with its DRAFT banner and a footer link to itself', async () => {
  renderAt('/privacy');
  expect(await screen.findByRole('heading', {level: 1, name: /Privacy & data handling/})).toBeVisible();
  expect(screen.getByRole('note')).toHaveTextContent(/DRAFT/);
  expectConductLink(screen.getByRole('heading', {name: 'Moderation'}).parentElement!);
  expect(screen.getByText(/optional feature such as writing tips/)).toHaveTextContent(/An access code keeps its own settings/);
  expect(screen.getByRole('contentinfo')).toContainElement(screen.getByRole('link', {name: LINK}));
});

test('the footer link on another page opens the privacy page', async () => {
  renderAt('/help/statements');
  await screen.findByRole('heading', {name: 'Writing good statements'});
  const link = within(screen.getByRole('contentinfo')).getByRole('link', {name: LINK});
  expect(link).toHaveAttribute('href', '/privacy');
  fireEvent.click(link);
  expect(await screen.findByRole('heading', {level: 1, name: /Privacy & data handling/})).toBeVisible();
});

test('the join screen links its privacy summary to the privacy page, in a new tab so the form is kept', async () => {
  server.use(http.get(url('/api/v1/conversations/community-strategy/participation-entry'), () => HttpResponse.json({data: {
    state: 'join',
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', descriptionHtml: '<p>x</p>', eligibilityLabel: null},
    pseudonyms: ['quiet-otter'],
    emailable: true,
    reveal: {cooldownDays: 30, windowEndDays: 60},
    links: {home: '/', conversation: '/c/community-strategy'},
  }})));
  renderAt('/accept/community-strategy');
  await screen.findByText(testMessages['accept-privacy-heading']!);
  const section = document.getElementById('accept-privacy-note')!;
  expectConductLink(section);
  expect(section.nextElementSibling).toBe(document.getElementById('consent-label'));
  expect(document.getElementById('consent-check')).not.toBeChecked();
  const link = within(section).getByRole('link', {name: new RegExp(`^${LINK}`)});
  expect(link).toHaveAttribute('href', '/privacy');
  expect(link).toHaveAttribute('target', '_blank');
});

test.each([
  ['/help/arguments', 'How moderators review arguments'],
  ['/help/moderating', 'Moderating contributions'],
])('the moderation guidance on %s links to the conduct policy', async (route, heading) => {
  renderAt(route);
  expectConductLink((await screen.findByRole('heading', {name: heading})).parentElement!);
});

test('the draft separates planned retention, report history and revocable sharing', async () => {
  renderAt('/privacy');
  const retention = await screen.findByText(/37 days after the final report is first published/);
  expect(retention).toHaveTextContent('The link is currently kept.');
  expect(retention).toHaveTextContent('current 60-day period');
  const history = screen.getByText(/earlier dated versions remain available/);
  expect(history).toHaveTextContent('Only organizers and site administrators');
  expect(history).toHaveTextContent('Stored copies omit your personal answer markers');
  const link = screen.getByText(/create an unlisted link/);
  expect(link).toHaveTextContent('You must confirm each action');
  expect(link).toHaveTextContent('Copies others made may remain.');
  expect(screen.getByText(/The separate link to a featured statement can be revoked/))
    .toHaveTextContent('that choice is permanent');
});
