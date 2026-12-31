import {focusManager, QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {delay, http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test, vi} from 'vitest';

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

function renderLane(path = '/consultations', client = createQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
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

  expect(screen.queryByRole('button', {name: '(about-contrib-heading)'})).toBeNull();
  expect(untranslatedCopy([document.querySelector('.home-container')], [...TITLES, 'Dev editor'])).toEqual([]);
});

function serveSession(state: 'authenticated' | 'voucher', username = 'Example editor') {
  server.use(http.get(new URL('/api/v1/session', globalThis.location.origin).toString(), () => HttpResponse.json({data: {
    state, user: state === 'authenticated' ? {username, emailable: true} : null,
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

  expect(screen.queryByRole('button', {name: '(about-contrib-heading)'})).toBeNull();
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

  // The catalogue orders the fields: title, pseudonym, remaining, state. "1 statement", not "1 statements".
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
  expect(screen.getByText('Username linking closes in 3 days')).toBeVisible();
  expect(screen.getByText('Username linking closes today')).toBeVisible();
  expect(screen.getByText('Username linking opens in 12 days')).toBeVisible();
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

const contributionsURL = new URL('/api/v1/contributions', location.origin).toString();
const contributions = [
  {title: 'Community strategy', href: '/c/community-strategy', phases: ['submission'], paused: true,
    counts: {reactions: 49, statements: 2, arguments: 4}},
  {title: 'Archive policy', href: '/c/archive-policy', phases: ['closed'], paused: false, statementFeatured: true,
    counts: {reactions: 51, statements: 3, arguments: 16}},
] satisfies components['schemas']['OwnContributionsResponse']['data']['consultations'];

function reached(element: HTMLElement, label: string) {
  const list = within(element).getByRole('list', {name: `${label} — milestones reached`});
  return within(list).getAllByRole('listitem').map((item) => item.textContent);
}

test('the private view replaces pseudonyms, counts only on demand and forgets the overview on exit', async () => {
  const requests: string[] = [];
  serveSession('authenticated');
  server.use(everyState(), http.get(contributionsURL, ({request}) => {
    requests.push(request.url);
    return HttpResponse.json({data: {consultations: contributions}});
  }));
  const client = createQueryClient();
  renderLane('/consultations', client);
  const button = await screen.findByRole('button', {name: 'Your contributions'});
  expect(requests).toEqual([]);
  expect(document.body).toHaveTextContent('quiet-otter');

  fireEvent.click(button);
  const panel = await screen.findByRole('region', {name: 'Your contributions'});
  expect(requests).toEqual([contributionsURL]);
  expect(button).toHaveAttribute('aria-pressed', 'true');
  expect(localStorage.getItem('home-mode')).not.toBe('contributions');
  expect(document.body).not.toHaveTextContent('quiet-otter');
  expect(panel).not.toHaveTextContent('Example editor');

  const total = within(panel).getByRole('region', {name: 'Across all consultations'});
  expect(within(total).getAllByText(/^[0-9]+$/, {selector: 'strong'}).map((el) => el.textContent))
    .toEqual(['100', '5', '20']);
  expect(reached(total, 'Reactions')).toEqual(['✓ 1', '✓ 10', '✓ 25', '✓ 50', '✓ 100']);
  expect(reached(total, 'Statements submitted')).toEqual(['✓ 1', '✓ 3', '✓ 5']);
  expect(reached(total, 'Arguments written')).toEqual(['✓ 5', '✓ 10', '✓ 20']);
  const [first, second] = within(panel).getAllByRole('article');
  expect(within(first!).getByRole('link', {name: 'Community strategy'})).toHaveAttribute('href', '/c/community-strategy');
  expect(first).toHaveTextContent('Explore');
  expect(first).toHaveTextContent('paused');
  expect(second).toHaveTextContent('Closed');
  const featured = /One of your statements was featured in the published report/;
  expect(second).toHaveTextContent(featured);
  expect(within(panel).getAllByText(featured)).toHaveLength(1);
  expect(within(second!).queryByRole('button')).toBeNull();
  expect(reached(first!, 'Reactions')).toEqual(['✓ 1', '✓ 10', '✓ 25']);
  expect(reached(first!, 'Statements submitted')).toEqual(['✓ 1']);
  expect(within(first!).queryByRole('list', {name: /Arguments written/})).toBeNull();
  expect(reached(second!, 'Arguments written')).toEqual(['✓ 5', '✓ 10']);

  fireEvent.click(screen.getByRole('button', {name: 'Your consultations'}));
  expect(panel).not.toBeInTheDocument();
  await waitFor(() => expect(client.getQueryData(['own-contributions'])).toBeUndefined());
  fireEvent.click(button);
  await screen.findByRole('region', {name: 'Your contributions'});
  expect(requests).toHaveLength(2);
});

test('a missing round withholds the combined reaction count and its milestones until retry', async () => {
  const [first, second] = contributions;
  server.use(everyState(), http.get(contributionsURL, () => HttpResponse.json({data: {consultations: [
    {...first, counts: {...first!.counts, reactions: null}}, second,
  ]}})));
  renderLane();
  fireEvent.click(await screen.findByRole('button', {name: 'Your contributions'}));
  const total = await screen.findByRole('region', {name: 'Across all consultations'});
  expect(screen.getAllByText('Unavailable')).toHaveLength(2);
  expect(within(total).queryByRole('list', {name: /Reactions/})).toBeNull();
  expect(reached(total, 'Arguments written')).toEqual(['✓ 5', '✓ 10', '✓ 20']);
  server.use(http.get(contributionsURL, () => HttpResponse.json({data: {consultations: contributions}})));
  fireEvent.click(screen.getByRole('button', {name: 'Try again'}));
  expect(await screen.findByText('100', {selector: 'strong'})).toBeVisible();
  expect(screen.queryByText('Unavailable')).toBeNull();
});

test('the private view handles failure and an empty account without echoing server details', async () => {
  server.use(everyState(), http.get(contributionsURL, () => HttpResponse.json(
    {error: {code: 'internal_error', message: 'Sensitive detail'}}, {status: 500})));
  renderLane();
  fireEvent.click(await screen.findByRole('button', {name: 'Your contributions'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Your contributions could not be loaded');
  expect(document.body).not.toHaveTextContent('Sensitive detail');
  server.use(http.get(contributionsURL, () => HttpResponse.json({data: {consultations: []}})));
  fireEvent.click(screen.getByRole('button', {name: 'Try again'}));
  expect(await screen.findByText(/You are not taking part in any consultation/)).toBeVisible();
  expect(screen.queryByText('Across all consultations')).toBeNull();
});

test('all contribution labels including milestones and phase names are translated', async () => {
  server.use(everyState(), http.get(contributionsURL, () => HttpResponse.json({data: {consultations: contributions}})));
  renderAsQqx();
  renderLane();
  fireEvent.click(await screen.findByRole('button', {name: '(about-contrib-heading)'}));
  const panel = await screen.findByRole('region', {name: '(about-contrib-heading)'});
  expect(untranslatedCopy([panel], contributions.map((item) => item.title))).toEqual([]);
});

test('Practice does not offer a private overview even for a Wikimedia account', async () => {
  server.use(everyState());
  serveSession('authenticated');
  server.use(http.get(contributionsURL, () => HttpResponse.json({data: {consultations: contributions}})));
  renderLane();
  fireEvent.click(await screen.findByRole('button', {name: 'Your contributions'}));
  await screen.findByRole('region', {name: 'Your contributions'});
  fireEvent.click(screen.getByRole('link', {name: 'Practice Environment'}));
  await waitFor(() => expect(screen.queryByRole('button', {name: 'Your contributions'})).toBeNull());
  expect(await screen.findByRole('button', {name: 'Your consultations'})).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('link', {name: 'Consultations'}));
  expect(await screen.findByRole('button', {name: 'Your contributions'})).toHaveAttribute('aria-pressed', 'false');
});

test('each link requires a preview, a fresh affirmative choice, and can be withdrawn', async () => {
  const url = contributionsURL + '/archive-policy/recognition';
  const content = {username: 'Example editor', title: 'Archive policy', statement: 'Keep archives searchable.'};
  const item = {selectionId: 7, content, preview: 'a'.repeat(64)};
  const token = 'b'.repeat(48);
  const choices: unknown[] = [];
  serveSession('authenticated');
  server.use(everyState(), http.get(contributionsURL, () => HttpResponse.json(
    {data: {consultations: [{...contributions[1], recognitionSlug: 'archive-policy'}]}})),
    http.get(url, () => HttpResponse.json({data: {items: [
      choices.length === 1 ? {...item, shared: true, token} : item,
    ]}})),
    http.put(url, async ({request}) => {
      choices.push(await request.json());
      return HttpResponse.json({data: {saved: true}});
    }));
  renderLane();
  fireEvent.click(await screen.findByRole('button', {name: 'Your contributions'}));
  fireEvent.click(await screen.findByText('Manage sharing of featured statements'));
  expect(await screen.findByText(content.statement)).toBeInTheDocument();
  expect(screen.getByText(/Others will be able to see which statement you wrote/)).toBeInTheDocument();
  const share = screen.getByRole('button', {name: 'Create link'});
  fireEvent.click(share);
  expect(choices).toEqual([]);
  fireEvent.click(screen.getByRole('checkbox', {name: /I agree to share/}));
  fireEvent.click(share);
  expect(await screen.findByLabelText('Link to share with others')).toHaveValue(location.origin + '/recognition#' + token);
  expect(choices).toEqual([{action: 'share', selectionId: 7, preview: item.preview, confirmDisclosure: true}]);
  fireEvent.click(screen.getByRole('button', {name: 'Deactivate link'}));
  expect(await screen.findByRole('checkbox', {name: /I agree to share/})).not.toBeChecked();
  expect(choices[1]).toEqual({action: 'revoke', selectionId: 7});
});

/** Leaves the tab and comes back, which reads the private view again. */
function returnToTab() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
}

const recognitionItem = {
  selectionId: 7, preview: 'a'.repeat(64),
  content: {username: 'Example editor', title: 'Archive policy', statement: 'Keep archives searchable.'},
};

function serveRecognition(read: () => void, preview = () => recognitionItem.preview) {
  serveSession('authenticated');
  server.use(everyState(),
    http.get(contributionsURL, async () => {
      read();
      await delay(100);
      return HttpResponse.json({data: {consultations: [{...contributions[1], recognitionSlug: 'archive-policy'}]}});
    }),
    http.get(contributionsURL + '/archive-policy/recognition', async () => {
      read();
      await delay(100);
      return HttpResponse.json({data: {items: [{...recognitionItem, preview: preview()}]}});
    }));
}

async function tickToShare() {
  fireEvent.click(await screen.findByRole('button', {name: 'Your contributions'}));
  fireEvent.click(await screen.findByText('Manage sharing of featured statements'));
  const tick = await screen.findByRole('checkbox', {name: /I agree to share/});
  fireEvent.click(tick);
  tick.focus();
  return tick;
}

test('returning to the tab keeps the open sharing controls, the tick and the focus', async () => {
  const read = vi.fn();
  serveRecognition(read);
  const client = createQueryClient();
  renderLane('/consultations', client);
  const tick = await tickToShare();
  const before = read.mock.calls.length;
  try {
    returnToTab();
    // Not inside act(), which would skip the renders between the request and its answer.
    await waitFor(() => {
      expect(read).toHaveBeenCalledTimes(before + 2);
      expect(client.isFetching()).toBe(0);
    });
    expect(tick).toBeInTheDocument();
    expect(tick).toBeChecked();
    expect(tick).toHaveFocus();
  } finally {
    focusManager.setFocused(undefined);
  }
});

test('a tick does not carry over to a preview that changed meanwhile', async () => {
  let preview = recognitionItem.preview;
  serveRecognition(() => {}, () => preview);
  renderLane();
  const tick = await tickToShare();
  preview = 'b'.repeat(64);
  try {
    returnToTab();
    await waitFor(() => expect(tick).not.toBeInTheDocument());
    expect(await screen.findByRole('checkbox', {name: /I agree to share/})).not.toBeChecked();
  } finally {
    focusManager.setFocused(undefined);
  }
});

test.each([
  ['another Wikimedia account', 'authenticated'],
  ['an access-code account', 'voucher'],
] as const)('returning to the tab with %s signed in closes the private view', async (_, state) => {
  serveRecognition(() => {});
  renderLane();
  await tickToShare();
  serveSession(state, 'Another editor');
  try {
    returnToTab();
    await waitFor(() => expect(screen.queryByRole('region', {name: 'Your contributions'})).toBeNull());
    expect(screen.queryByText(recognitionItem.content.statement)).toBeNull();
  } finally {
    focusManager.setFocused(undefined);
  }
});

test('a refresh that fails on returning to the tab hides the private view', async () => {
  serveRecognition(() => {});
  renderLane();
  await tickToShare();
  server.use(http.get(contributionsURL, () => HttpResponse.json({error: {code: 'unauthorized'}}, {status: 401})));
  try {
    returnToTab();
    expect(await screen.findByText(/Your contributions could not be loaded/)).toBeVisible();
    expect(screen.queryByRole('region', {name: 'Your contributions'})).toBeNull();
  } finally {
    focusManager.setFocused(undefined);
  }
});

test('the public credit sends the fragment only in the recognition request header', async () => {
  const token = 'c'.repeat(48);
  let withdrawn = false;
  server.use(http.get(new URL('/api/v1/recognition', location.origin).toString(), ({request}) => {
    expect(request.headers.get('X-Recognition-Link')).toBe(token);
    expect(request.url).not.toContain(token);
    if (withdrawn) return HttpResponse.json({error: {code: 'not_found'}}, {status: 404});
    return HttpResponse.json({data: {title: 'Archives', username: 'Editor', statement: 'Keep archives searchable.'}});
  }));
  renderLane('/recognition#' + token);
  expect(await screen.findByText('Keep archives searchable.')).toBeInTheDocument();
  expect(screen.getByText(/Editor wrote this featured statement/)).toBeInTheDocument();
  withdrawn = true;
  try {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    expect(await screen.findByText('This featured statement is unavailable.')).toBeVisible();
    expect(screen.queryByText(/Editor wrote/)).toBeNull();
    expect(screen.queryByText('Keep archives searchable.')).toBeNull();
  } finally {
    focusManager.setFocused(undefined);
  }
});
