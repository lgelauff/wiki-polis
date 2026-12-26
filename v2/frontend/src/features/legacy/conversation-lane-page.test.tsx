import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

type Card = components['schemas']['ConversationCard'];
type Output = components['schemas']['ConversationOutput'];

/** The server still sends English labels for outputs and the scheduled phase, as a fallback
 *  the SPA ignores when the catalogue has the identifier. These are deliberately unlike the
 *  catalogue's English, so a component echoing the server shows up as the wrong text. */
const SERVER_ENGLISH = 'SERVER ENGLISH';

function output(key: string, ready: boolean): Output {
  return {
    key, label: SERVER_ENGLISH, status: 'provisional', symbol: key,
    tooltip: SERVER_ENGLISH, pending: SERVER_ENGLISH, ready,
    href: ready ? `/c/community-strategy/outputs/${key}` : null,
  };
}

function card(slug: string, title: string, overrides: Partial<Card> = {}): Card {
  return {
    slug, title, relationship: 'joined', participantState: 'needs_attention',
    pseudonym: 'quiet-otter', status: 'open', closedAt: null, phases: ['submission'],
    statementsRemaining: null, scheduledTransition: null, reveal: null, outputs: [],
    capabilities: {join: false, participate: true, moderate: false},
    links: {self: `/c/${slug}`, about: `/c/${slug}/about`},
    ...overrides,
  };
}

/** One card in every state the lane can show, so a single render reaches every string. */
const TITLES = ['Community strategy', 'Movement charter', 'Grants review', 'Budget round', 'Archive policy', 'Open board', 'Moderated board'];

function everyState(authenticated = true) {
  return http.get(new URL('/api/v1/conversations', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
    space: 'real',
    authenticated,
    groups: {
      needsAttention: [card('community-strategy', 'Community strategy', {
        statementsRemaining: 1,
        phases: ['informed_voting'],
        scheduledTransition: {at: '2026-10-01T12:00:00Z', target: 'informed_voting', targetLabel: SERVER_ENGLISH},
        reveal: {state: 'open', daysRemaining: 3},
        outputs: [output('initial-clustering', true), output('argument-map', false)],
      })],
      caughtUp: [card('movement-charter', 'Movement charter', {participantState: 'caught_up', statementsRemaining: 0, reveal: {state: 'pending', daysRemaining: 12}})],
      inactive: [
        card('grants-review', 'Grants review', {participantState: 'inactive', status: 'paused'}),
        card('budget-round', 'Budget round', {participantState: 'inactive', status: 'open'}),
      ],
      archived: [card('archive-policy', 'Archive policy', {
        participantState: 'archived', status: 'archived', closedAt: '2026-08-31T23:30:00Z',
        phases: ['closed'], reveal: {state: 'open', daysRemaining: 0},
      })],
      available: [card('open-board', 'Open board', {relationship: 'available', participantState: null, pseudonym: null})],
      moderating: [card('moderated-board', 'Moderated board', {relationship: 'moderating', participantState: null, status: 'archived', links: {self: '/c/moderated-board', about: '/c/moderated-board/about', admin: '/admin/conversations/9'}})],
    },
  }}));
}

function renderLane() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/consultations']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test('under qqx, nothing on the signed-in lane is English except the consultations', async () => {
  server.use(everyState());
  renderAsQqx();
  renderLane();
  await screen.findByRole('heading', {name: '(home-section-needs-attention)'});

  const content = [...TITLES, 'quiet-otter', 'Aug 2026', '1 Oct 2026, 12:00 UTC'];
  expect(untranslatedCopy([document.querySelector('.home-container'), document.getElementById('output-dialog')], content)).toEqual([]);
});

test('the flow diagram is a heading and an ordered list of the three rounds', async () => {
  server.use(everyState());
  renderAsQqx();
  renderLane();
  const diagram = await screen.findByRole('region', {name: '(flow-title)'});

  // Catches the diagram going back to a picture: its words have to be text a screen reader
  // can move through and a translation can reach, in the order the rounds happen.
  expect(within(diagram).getByText('(flow-subtitle)')).toBeVisible();
  const rounds = within(within(diagram).getByRole('list')).getAllByRole('listitem');
  expect(rounds.map((round) => within(round).getByRole('heading', {level: 3}).textContent)).toEqual([
    '(flow-explore-title)', '(flow-arguments-title)', '(flow-informed-title)',
  ]);
  ['explore', 'arguments', 'informed'].forEach((round, index) => {
    expect(within(rounds[index]!).getByText(`(flow-${round}-body)`)).toBeVisible();
    expect(within(rounds[index]!).getByText(`(flow-${round}-learn)`)).toBeVisible();
    expect(within(rounds[index]!).getByText('(flow-learn-label)')).toBeVisible();
  });
  expect(within(diagram).getByText('(flow-outcome)')).toBeVisible();
});

test('the drawings in the flow diagram carry no text', async () => {
  server.use(everyState());
  renderLane();
  const diagram = await screen.findByRole('region', {name: 'How a consultation process works'});

  // Catches English painted back into a drawing, where no translation can reach it and a
  // screen reader would read it out twice.
  const drawings = [...diagram.querySelectorAll('svg')];
  expect(drawings.length).toBeGreaterThan(0);
  expect(diagram.querySelectorAll('svg text')).toHaveLength(0);
  expect(drawings.filter((svg) => !svg.closest('[aria-hidden="true"]'))).toEqual([]);
  // Colours come from the .flow-svg-* classes, so the drawings follow the design tokens.
  expect(diagram.querySelectorAll('[fill^="#"], [stroke^="#"]')).toHaveLength(0);
});

test('under qqx, nothing on the signed-out lane is English', async () => {
  server.use(
    everyState(false),
    http.get(new URL('/api/v1/session', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
      state: 'anonymous', user: null, capabilities: {administerSite: false}, csrfToken: 'test-csrf-token',
      developerLogins: [{username: 'Dev editor', href: '/dev-login/Dev%20editor'}], gitVersion: 'test-version',
      locales: {current: 'en', available: [{code: 'en', name: 'English'}]}, links: {login: '/login', logout: '/logout'},
    }})),
  );
  renderAsQqx();
  renderLane();
  await screen.findByRole('heading', {name: '(home-open-consultations)'});

  expect(untranslatedCopy([document.querySelector('.home-container')], [...TITLES, 'Dev editor'])).toEqual([]);
});

function serveSession(state: 'authenticated' | 'voucher') {
  server.use(http.get(new URL('/api/v1/session', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
    state, user: state === 'authenticated' ? {username: 'Example editor', emailable: true} : null,
    voucherConsultation: state === 'voucher' ? {slug: 'community-strategy', title: 'Community strategy'} : null,
    capabilities: {administerSite: false}, csrfToken: 'test-csrf-token', developerLogins: [],
    gitVersion: 'test-version', locales: {current: 'en', available: [{code: 'en', name: 'English'}]},
    links: {login: '/login', logout: '/logout'},
  }})));
}

test('a single-consultation account gets one link to log in with another account', async () => {
  server.use(everyState());
  serveSession('voucher');
  renderAsQqx();
  renderLane();
  await screen.findByRole('heading', {name: '(home-section-needs-attention)'});

  // A Wikimedia login would replace the current account without confirmation.
  const link = screen.getByRole('link', {name: '(home-single-account-login-more)'});
  expect(link).toHaveAttribute('href', '/switch-account');
  expect(untranslatedCopy([document.querySelector('.home-container')], [...TITLES, 'quiet-otter', 'Aug 2026', '1 Oct 2026, 12:00 UTC'])).toEqual([]);
});

test('a moderator without site admin rights can open Admin home from their consultation list', async () => {
  server.use(everyState());
  serveSession('authenticated');
  renderLane();
  const section = within(await screen.findByRole('region', {name: 'You moderate'}));
  expect(section.getByRole('link', {name: 'Open Admin home'})).toHaveAttribute('href', '/admin');
});

test('a Wikimedia account is not offered the other-account link', async () => {
  server.use(everyState());
  serveSession('authenticated');
  renderAsQqx();
  renderLane();
  await screen.findByRole('heading', {name: '(home-section-needs-attention)'});

  expect(screen.queryByRole('link', {name: '(home-single-account-login-more)'})).not.toBeInTheDocument();
});

test('a card announces its state as one label, with the count pluralised', async () => {
  server.use(everyState());
  renderLane();

  // Fragments joined in order: title, pseudonym, remaining, state. "1 statement", not "1 statements".
  expect(await screen.findByRole('link', {name: 'Community strategy — your pseudonym: quiet-otter — 1 statement to respond to — continue'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Movement charter — your pseudonym: quiet-otter — you have responded to all statements currently available'})).toBeVisible();
  expect(screen.getByRole('link', {name: 'Grants review — your pseudonym: quiet-otter — inactive'})).toBeVisible();
  // The section is headed "Closed", so the card says closed too -- not the internal "archived".
  expect(screen.getByRole('link', {name: 'Archive policy — your pseudonym: quiet-otter — closed'})).toBeVisible();
});

test('output symbols and the scheduled phase read the catalogue, not the server English', async () => {
  server.use(everyState());
  renderLane();

  const pending = await screen.findByRole('button', {name: 'After the Arguments phase: the argument map'});
  expect(screen.getByRole('link', {name: 'After the Explore phase: topic and participant clustering'})).toBeVisible();
  expect(screen.queryByText(SERVER_ENGLISH)).not.toBeInTheDocument();
  expect(document.body.innerHTML).not.toContain(SERVER_ENGLISH);

  fireEvent.click(pending);
  expect(screen.getByRole('dialog', {name: 'Argument map'})).toHaveTextContent(/opens when the featured statements are visible/);

  const chip = screen.getByText(/^Next:/);
  expect(chip).toHaveTextContent('Next: Informed opinion 1 Oct 2026, 12:00');
  expect(chip.querySelector('time')).toHaveAttribute('title', 'Shown in your local timezone');
});

test('a timeline symbol can be tapped without following the card link', async () => {
  server.use(everyState());
  renderLane();
  const symbol = (await screen.findAllByRole('img', {name: 'Informed opinion'}))[0]!;
  expect(symbol.closest('a')).toBeNull();
  expect(symbol).toHaveAttribute('tabindex', '0');
  fireEvent.click(symbol);
  expect(symbol).toHaveFocus();
  expect(symbol).toHaveAttribute('data-name', 'Informed opinion');
  expect(screen.getByText('Username linking')).toBeVisible();
});

test('a closed card shows its month, and the reveal chips their days', async () => {
  server.use(everyState());
  renderLane();

  await screen.findByRole('heading', {name: 'Closed'});
  // 23:30 UTC on 31 August is still August, whatever zone the reader is in.
  expect(screen.getByText('Aug 2026')).toBeVisible();
  expect(screen.getByText('Username linking closes in 3d')).toBeVisible();
  expect(screen.getByText('Username linking closes today')).toBeVisible();
  expect(screen.getByText('Username linking opens in 12d')).toBeVisible();
  expect(screen.getByText('paused')).toBeVisible();
  // An inactive consultation that is not paused is between phases.
  expect(screen.getByText('waiting')).toBeVisible();
});

test('dates follow the language the reader chose, not the browser', async () => {
  // The test runtime's own locale is en-US. Choosing Dutch must give Dutch dates even where
  // the copy around them is still English, as it is for any message not yet translated.
  server.use(everyState());
  globalThis.history.replaceState(null, '', '/?uselang=nl');
  renderLane();

  expect(await screen.findByText('aug 2026')).toBeVisible();
  expect(screen.getByText(/^Next:/)).toHaveTextContent('Next: Informed opinion 1 okt 2026, 12:00');
});

test('a Wikimedia user can request a consultation and sees the pending decision', async () => {
  const sent: unknown[] = [];
  server.use(everyState(), http.post(new URL('/api/v1/consultation-requests', location.origin).toString(),
    async ({request}) => {
      sent.push(await request.json());
      return HttpResponse.json({data: {title: 'Town trees', reason: null, status: 'pending'}}, {status: 201});
    }));
  renderLane();
  fireEvent.click(await screen.findByText('Request a consultation'));
  fireEvent.change(screen.getByLabelText('Proposed title'), {target: {value: 'Town trees'}});
  fireEvent.change(screen.getByLabelText('What would your community like to decide?'), {target: {value: 'Which trees?'}});
  fireEvent.click(screen.getByRole('button', {name: 'Send request'}));
  expect(await screen.findByText('Your request for “Town trees” is waiting for review.')).toBeVisible();
  expect(sent).toEqual([{title: 'Town trees', purpose: 'Which trees?'}]);
  expect(screen.queryByText('Send request')).toBeNull();
});

test('tasks link to open phases and separate optional linking from work', async () => {
  const attention = card('trees', 'Town trees', {
    tasks: {explore: 3, rate: 1}, links: {
      self: '/c/trees', about: '/c/trees/about', arguments: '/c/trees#tab-arguments', explore: '/c/trees',
    },
  });
  const archived = card('budget', 'Budget', {
    participantState: 'archived', status: 'archived', reveal: {state: 'open', daysRemaining: 3},
    links: {self: '/c/budget', about: '/c/budget/about', identityReveal: '/c/budget/reveal'},
  });
  server.use(http.get(new URL('/api/v1/conversations', location.origin).toString(), () => HttpResponse.json({data: {
    space: 'real', authenticated: true, groups: {
      needsAttention: [attention], caughtUp: [], inactive: [], archived: [archived], available: [], moderating: [],
    },
  }})));
  renderLane();
  const heading = await screen.findByRole('heading', {name: 'What you can do now'});
  expect(screen.queryByRole('link', {name: 'Open Admin home'})).toBeNull();
  const tasks = within(heading.closest('section')!);
  expect(tasks.getByRole('link', {name: /Review and mark helpful arguments/})).toHaveAttribute('href', '/c/trees#tab-arguments');
  expect(tasks.getAllByRole('link')).toHaveLength(2);
  expect(screen.getByText('You can stay anonymous by doing nothing.')).toBeVisible();
  expect(screen.getByRole('link', {name: /Budget.*Username linking/})).toHaveAttribute('href', '/c/budget/reveal');
});
