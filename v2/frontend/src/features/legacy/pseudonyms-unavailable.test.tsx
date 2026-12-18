import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const ENTRY_URL = url('/api/v1/conversations/community-strategy/participation-entry');
const SUGGESTIONS_URL = url('/api/v1/conversations/community-strategy/pseudonym-suggestions');

const NAMES = ['quiet-otter', 'bright-fox', 'steady-heron', 'calm-wren', 'bold-lynx'];

const JOIN_ENTRY = {data: {
  state: 'join',
  conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', descriptionHtml: '', eligibilityLabel: null},
  pseudonyms: NAMES,
  emailable: true,
  reveal: {cooldownDays: 30, windowEndDays: 60},
  links: {home: '/', conversation: '/c/community-strategy'},
}};

/** The 503 both reads answer when the server finds no five free pseudonyms (#560). */
const unavailable = () => HttpResponse.json({error: {
  code: 'pseudonyms_unavailable',
  message: 'Server-side English that must not reach the page.',
}}, {status: 503});

function renderJoin() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/accept/community-strategy']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test('an entry read that found no free pseudonyms shows the could-not-generate message, and Try again loads the join form', async () => {
  renderAsQqx();
  let free = false;
  let requests = 0;
  server.use(http.get(ENTRY_URL, () => {
    requests += 1;
    return free ? HttpResponse.json(JOIN_ENTRY) : unavailable();
  }));
  renderJoin();

  await screen.findByRole('heading', {name: '(errorpage-500-title)'});
  expect(screen.getByRole('alert')).toHaveTextContent('(accept-js-error)');
  expect(document.getElementById('accept-form')).toBeNull();
  // Not asked again by itself: a retry would only repeat the same search.
  expect(requests).toBe(1);
  expect(untranslatedCopy([document.querySelector('.container')])).toEqual([]);
  expect(document.body).not.toHaveTextContent('Server-side English');

  free = true;
  fireEvent.click(screen.getByRole('button', {name: '(forbidden-elig-try-again)'}));

  await waitFor(() => expect(document.getElementById('accept-form')).not.toBeNull());
  expect(requests).toBe(2);
  expect(document.querySelectorAll('#pseudonym-options input[type="radio"]')).toHaveLength(NAMES.length);
});

test('Try again that fails again shows the message again', async () => {
  renderAsQqx();
  let requests = 0;
  server.use(http.get(ENTRY_URL, () => {
    requests += 1;
    return unavailable();
  }));
  renderJoin();

  fireEvent.click(await screen.findByRole('button', {name: '(forbidden-elig-try-again)'}));

  await waitFor(() => expect(requests).toBe(2));
  expect(await screen.findByRole('alert')).toHaveTextContent('(accept-js-error)');
});

test('a reroll that found no free pseudonyms announces the could-not-generate message and keeps the options', async () => {
  renderAsQqx();
  server.use(
    http.get(ENTRY_URL, () => HttpResponse.json(JOIN_ENTRY)),
    http.get(SUGGESTIONS_URL, unavailable),
  );
  renderJoin();
  await waitFor(() => expect(document.getElementById('accept-form')).not.toBeNull());

  fireEvent.click(document.querySelector('.reroll-btn')!);

  await waitFor(() => expect(document.getElementById('pseudonym-status')).toHaveTextContent('(accept-js-error)'));
  const offered = Array.from(document.querySelectorAll<HTMLInputElement>('#pseudonym-options input[type="radio"]'));
  expect(offered.map((input) => input.value)).toEqual(NAMES);
  expect(document.body).not.toHaveTextContent('Server-side English');
});
