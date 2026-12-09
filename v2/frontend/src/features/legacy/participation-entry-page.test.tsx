import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';
import {testMessages} from '../../test/handlers';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';

type JoinEntry = components['schemas']['JoinParticipationEntry'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const ENTRY_URL = url('/api/v1/conversations/community-strategy/participation-entry');
const PARTICIPATION_URL = url('/api/v1/conversations/community-strategy/participation');
const I18N_URL = url('/api/v1/i18n/:locale');

const TITLE = 'Community strategy';
const PSEUDONYM = 'quiet-otter';
const DESCRIPTION = 'Shape the next chapter together.';

/** Markup a participant or an organizer could type into a field that reaches a `richHtml`
 *  sink. Rendered as text it is harmless; rendered as markup it is an element. */
const HOSTILE = '<img src=x onerror="alert(1)">';

/** Renders the join screen through the app router with the test catalogue. */
function renderJoin() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/accept/community-strategy']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The join payload, with room for the values the organizer and the participant control. */
function serveJoinEntry(overrides: Partial<JoinEntry> = {}, conversation: Partial<JoinEntry['conversation']> = {}) {
  server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
    state: 'join',
    conversation: {id: 7, slug: 'community-strategy', title: TITLE, descriptionHtml: `<p>${DESCRIPTION}</p>`, eligibilityLabel: null, ...conversation},
    pseudonyms: [PSEUDONYM, 'bright-fox', 'steady-heron'],
    emailable: true,
    reveal: {cooldownDays: 30, windowEndDays: 60},
    links: {home: '/', conversation: '/c/community-strategy'},
    ...overrides,
  }})));
}

/** The 403 the participation POST returns when the eligibility check refuses or cannot run.
 *  `displayMessage` carries Proto's own English diagnostic about the checker, which the page
 *  must ignore in favour of the catalogue. */
function serveEligibilityRefusal(status: 'ineligible' | 'unavailable', displayMessage: string | null = null) {
  server.use(http.post(PARTICIPATION_URL, () => HttpResponse.json({error: {
    code: status === 'unavailable' ? 'eligibility_unavailable' : 'eligibility_denied',
    message: 'Eligibility could not be confirmed.',
    details: {status, displayMessage},
  }}, {status: 403})));
}

/** Resolves once the join form is on screen. Named by element id rather than by copy,
 *  because several tests below serve a catalogue whose values are not the shipped English. */
function joinForm() {
  return waitFor(() => {
    const form = document.getElementById('accept-form');
    if (!form) throw new Error('the join form did not render');
    return form;
  });
}

/** Consents and submits, the only route to the not-eligible page. */
async function submitJoin() {
  await joinForm();
  fireEvent.click(document.getElementById('consent-check')!);
  fireEvent.click(document.getElementById('submit-btn')!);
}

test('an unticked consent box sends no join, and a ticked one sends the tick (#341)', async () => {
  const bodies: unknown[] = [];
  serveJoinEntry();
  server.use(http.post(PARTICIPATION_URL, async ({request}) => {
    bodies.push(await request.json());
    return HttpResponse.json({data: {
      pseudonym: PSEUDONYM,
      notifications: {email: false, talkPage: false},
      links: {conversation: '/c/community-strategy', about: '/c/community-strategy/about'},
    }}, {status: 201});
  }));
  renderJoin();
  const form = await joinForm();
  // A `noValidate` here would let an unticked join through to the server.
  expect(form).not.toHaveAttribute('novalidate');

  fireEvent.click(document.getElementById('submit-btn')!);
  // Give a request that should not exist the chance to arrive before asserting its absence.
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(bodies).toHaveLength(0);

  fireEvent.click(document.getElementById('consent-check')!);
  fireEvent.click(document.getElementById('submit-btn')!);
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({consent: true, pseudonym: PSEUDONYM});
});

test('the join screen renders its copy from the catalogue', async () => {
  renderJoin();
  expect(await screen.findByText(testMessages['accept-choose-pseudonym']!)).toBeVisible();
  // Catches the consent tick becoming optional: it is the only thing standing between a
  // participant and a CC0 release they did not agree to.
  expect(document.getElementById('consent-check')).toBeRequired();
  // Catches a key that is renamed, missing from en.json, or wired to the wrong element: the
  // page then shows the raw key or other text. The form still submits in that state, so the
  // consent text and the privacy heading, which the participant agrees under, are checked by name.
  expect(screen.getByText(testMessages['accept-consent']!)).toBeVisible();
  expect(screen.getByRole('heading', {name: testMessages['accept-privacy-heading']!})).toBeVisible();
  expect(screen.getByText(testMessages['accept-privacy-summary']!)).toBeVisible();
  expect(screen.getByRole('button', {name: testMessages['accept-reroll-aria']!})).toBeVisible();
});

test('the licence sentence keeps its link inside one message', async () => {
  renderJoin();
  // Catches the link leaving the sentence or turning into visible markup: the message losing
  // its $1 (easy in a translation), or richHtml being swapped for plain text rendering. Scoped
  // to this paragraph because the shell footer renders a second CC0 link.
  await screen.findByRole('heading', {name: testMessages['accept-privacy-heading']!});
  const section = document.getElementById('accept-licence-note');
  expect(section).not.toBeNull();
  const link = within(section!).getByRole('link', {name: /CC0/});
  expect(link).toHaveAttribute('href', 'https://creativecommons.org/publicdomain/zero/1.0/');
  expect(link.closest('p')?.textContent).toContain('released into the public domain (CC0');
});

test('the privacy block is one short section with one link to the privacy policy', async () => {
  renderJoin();
  await joinForm();
  const block = document.getElementById('accept-privacy-note')!;
  // Catches the "Privacy & data handling" fold-out coming back (#569c): the details live on
  // /privacy now, so the join page carries no disclosure widget of its own.
  expect(document.querySelector('#accept-form details')).toBeNull();
  expect(document.querySelector('#accept-form summary')).toBeNull();
  // Catches the CC0 sentence splitting back out into a section with its own heading.
  expect(within(block).getAllByRole('heading')).toHaveLength(1);
  expect(document.getElementById('accept-licence-note')!.closest('#accept-privacy-note')).toBe(block);
  // Catches the privacy link going missing or being duplicated inside the join form; the
  // shell footer has its own, outside the form.
  const form = document.getElementById('accept-form')!;
  const privacyLinks = within(form).getAllByRole('link').filter((link) => link.getAttribute('href') === '/privacy');
  expect(privacyLinks).toHaveLength(1);
  expect(block).toContainElement(privacyLinks[0]!);
});

test('the privacy block and the consent label render the keys they are wired to', async () => {
  renderAsQqx();
  renderJoin();
  await joinForm();
  // Catches the consent label being rewired to another key: #517 records consent_version from
  // accept-consent's English for a Wikimedia account, so the key it ticks must stay
  // accept-consent (a code account's variant is checked below).
  expect(document.getElementById('consent-label')!.textContent).toBe('(accept-consent)');
  const block = document.getElementById('accept-privacy-note')!;
  const link = within(block).getByRole('link', {name: /^\(base-privacy-link\)/});
  expect(link).toHaveAttribute('href', '/privacy');
  expect(within(block).getByRole('heading').textContent).toBe('(accept-privacy-heading)');
});

test('the invite-only page names the consultation inside one sentence', async () => {
  server.use(http.get(
    ENTRY_URL,
    () => HttpResponse.json({data: {
      state: 'invite_denied', viewer: 'refused', certainty: 'known', reason: 'access-invite-required',
      conversation: {id: 7, slug: 'community-strategy', title: TITLE},
      canModerate: false,
      links: {home: '/', manageInvites: null},
    }}),
  ));
  renderJoin();
  // Catches the organizer's title going missing from the sentence, e.g. $1 not being passed.
  expect(await screen.findByText(new RegExp(TITLE))).toBeVisible();
  expect(screen.getByText(/restricted to invited participants/)).toBeVisible();
});

// The message catalogue the page actually renders, rather than the English a hardcoded
// literal would render identically. A test that asserts en.json's own words passes whether
// the words come from msg() or from the source file, so these serve values no literal could
// produce and assert where each parameter lands.

test('the licence link lands where the message puts it, not where the code does', async () => {
  server.use(http.get(I18N_URL, () => HttpResponse.json({...testMessages, 'accept-licence-intro': 'BEFORE $1 AFTER'})));
  renderJoin();
  await joinForm();

  // Catches the sentence being assembled in code around a hardcoded link — text before the
  // link, text after it — which reads correctly in English and cannot be reordered in a
  // language that puts the object first.
  const section = document.getElementById('accept-licence-note')!;
  const link = within(section).getByRole('link', {name: /CC0/});
  expect(link.closest('p')!.textContent).toBe(`BEFORE ${testMessages['accept-licence-link']} ${testMessages['common-opens-in-new-tab']} AFTER`);
});

test('the submit button puts the pseudonym where the message asks for it', async () => {
  server.use(http.get(I18N_URL, () => HttpResponse.json({...testMessages, 'accept-submit': '$1 JOIN'})));
  renderJoin();
  await joinForm();

  // Catches the button label being built in code around the chosen name, which fixes the
  // name's position and leaves a translator no way to move it.
  const button = document.getElementById('submit-btn')!;
  expect(button.textContent).toBe(`${PSEUDONYM} JOIN`);
  expect(button.querySelector('#chosen-name')!.textContent).toBe(PSEUDONYM);
});

test('the not-eligible page names the requirement the organizer configured', async () => {
  serveJoinEntry({}, {eligibilityLabel: 'Extended-confirmed editors'});
  serveEligibilityRefusal('ineligible');
  renderJoin();
  await submitJoin();
  await screen.findByRole('heading', {name: testMessages['forbidden-elig-heading']!});

  // Catches the organizer's label leaving the sentence or losing its emphasis, and the
  // catalogue's fallback reason being replaced by the API's own English message.
  const requirement = screen.getByText(/eligibility requirement/);
  expect(requirement.textContent).toBe('This consultation has an eligibility requirement: Extended-confirmed editors.');
  expect(requirement.querySelector('strong')!.textContent).toBe('Extended-confirmed editors');
  expect(screen.getByText(testMessages['forbidden-elig-criteria']!)).toBeVisible();
  // Catches a tab title that is left at the shell default, or that drops the consultation.
  expect(document.title).toBe(`Not eligible — ${TITLE} — Proto`);
});

test('without a configured label the requirement sentence still ends in a full stop', async () => {
  serveJoinEntry();
  serveEligibilityRefusal('ineligible');
  renderJoin();
  await submitJoin();
  await screen.findByRole('heading', {name: testMessages['forbidden-elig-heading']!});

  // Catches the labelled sentence being reused with an empty $1, which ends the line with a
  // dangling colon. The two sentences are separate messages so each can be punctuated.
  expect(screen.getByText(/eligibility requirement/).textContent).toBe('This consultation has an eligibility requirement.');
});

test('a checker that cannot answer says so, rather than refusing the participant', async () => {
  serveJoinEntry();
  serveEligibilityRefusal('unavailable');
  renderJoin();
  await submitJoin();
  await screen.findByRole('heading', {name: testMessages['forbidden-elig-heading']!});

  // Catches the unavailable branch falling through to the criteria message, which tells an
  // eligible participant their account was rejected when the checker was merely down.
  expect(screen.getByText(testMessages['forbidden-elig-unavailable']!)).toBeVisible();
  expect(screen.queryByText(testMessages['forbidden-elig-criteria']!)).toBeNull();
});

test('the not-eligible page takes focus from the form it replaces', async () => {
  serveJoinEntry();
  serveEligibilityRefusal('ineligible');
  renderJoin();
  await submitJoin();
  const heading = await screen.findByRole('heading', {name: testMessages['forbidden-elig-heading']!});

  // Catches focus left on a submit button that no longer exists, which drops a keyboard or
  // screen-reader user at the top of the document with nothing announced.
  await waitFor(() => expect(heading).toHaveFocus());
  expect(heading).toHaveAttribute('tabindex', '-1');
});

test.each([
  ['ineligible', 'forbidden-elig-criteria'],
  ['unavailable', 'forbidden-elig-unavailable'],
] as const)(
  'a %s refusal ignores the English diagnostic the API sends alongside it',
  async (status, key) => {
    renderAsQqx();
    serveJoinEntry();
    serveEligibilityRefusal(status, 'The eligibility checker is not configured.');
    renderJoin();
    await submitJoin();
    await screen.findByRole('heading', {name: '(forbidden-elig-heading)'});

    // Catches `displayMessage` coming back: it is Proto's own English about its checker,
    // which no participant can act on and no translator ever sees.
    expect(screen.getByText(`(${key})`)).toBeVisible();
    expect(screen.queryByText(/eligibility checker/)).toBeNull();
  },
);

test.each([
  ['pseudonym_unavailable', 409, 'accept-js-taken'],
  ['join_closed', 409, 'accept-err-closed'],
  ['validation_failed', 400, 'accept-err-join'],
  ['conflict', 409, 'accept-err-join'],
  ['rate_limited', 429, 'accept-err-join'],
  ['unauthorized', 401, 'common-err-nologin'],
] as const)(
  'a %s from the join form shows catalogue copy, not the server message',
  async (code, status, key) => {
    renderAsQqx();
    serveJoinEntry();
    server.use(http.post(PARTICIPATION_URL, () => HttpResponse.json(
      {error: {code, message: 'Server-side English that must not reach the page.'}}, {status},
    )));
    renderJoin();
    await submitJoin();

    // Catches the server's English reaching the participant under the submit button.
    expect(await screen.findByRole('alert')).toHaveTextContent(`(${key})`);
    expect(document.body).not.toHaveTextContent('Server-side English');
  },
);

test('without a confirmed email the note keeps its link inside the sentence', async () => {
  serveJoinEntry({emailable: false});
  renderJoin();
  await joinForm();

  // Catches the note being split around a hardcoded link, which pins the link to the start of
  // the sentence, and catches the checkbox still being offered for an address that cannot
  // receive anything.
  expect(screen.queryByRole('checkbox', {name: testMessages['accept-notify-email']!})).toBeNull();
  const link = screen.getByRole('link', {name: /Check your email settings on Meta-Wiki/});
  const note = link.closest('p')!;
  expect(note.textContent).toBe('Email notifications are unavailable because your Wikimedia account cannot receive email. Check your email settings on Meta-Wiki (opens in new window) and return to enable this.');
  expect(link).toHaveAttribute('href', 'https://meta.wikimedia.org/wiki/Special:Preferences#mw-prefsection-personal');
  // Catches the new tab going unannounced: the participant leaves to set an address and has
  // to come back to this form, so the page says both that it opens away and to return.
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener');
  expect(within(link).getByText(testMessages['common-opens-in-new-tab']!.trim())).toHaveClass('sr-only');
});

test('a hostile consultation title stays text on the invite-only page', async () => {
  server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
    state: 'invite_denied', viewer: 'refused', certainty: 'known', reason: 'access-invite-required',
    conversation: {id: 7, slug: 'community-strategy', title: HOSTILE},
    canModerate: false,
    links: {home: '/', manageInvites: null},
  }})));
  renderJoin();
  const body = await screen.findByText(/restricted to invited participants/);

  // Catches escapeHtml going missing from this call site. The title is organizer-controlled
  // and the sentence is a richHtml sink, so unescaped it becomes an element in the page.
  expect(body.textContent).toContain(HOSTILE);
  expect(document.querySelector('img')).toBeNull();
});

test('hostile organizer and participant values stay text on the join and not-eligible pages', async () => {
  serveJoinEntry({pseudonyms: [HOSTILE]}, {title: HOSTILE, eligibilityLabel: HOSTILE});
  serveEligibilityRefusal('ineligible');
  renderJoin();
  await joinForm();

  // Catches escapeHtml going missing from the submit button, whose parameter is the name the
  // participant picked, and from the eligibility sentence, whose label the organizer typed.
  expect(document.getElementById('submit-btn')!.textContent).toBe(`Join consultation as ${HOSTILE} →`);
  expect(document.querySelector('img')).toBeNull();

  await submitJoin();
  await screen.findByRole('heading', {name: testMessages['forbidden-elig-heading']!});
  expect(screen.getByText(/eligibility requirement/).textContent).toBe(`This consultation has an eligibility requirement: ${HOSTILE}.`);
  expect(document.querySelector('img')).toBeNull();
});

test.each([true, false])(
  'under qqx, nothing on the join screen is English (emailable: %s)',
  async (emailable) => {
    renderAsQqx();
    serveJoinEntry({emailable});
    renderJoin();
    await joinForm();

    // Catches copy that never reached the catalogue on the screen where the participant
    // agrees to CC0 and to the username link being kept — including the branch that only a
    // participant without a confirmed wiki email address ever sees.
    const content = [TITLE, DESCRIPTION, PSEUDONYM, 'bright-fox', 'steady-heron'];
    expect(untranslatedCopy([document.querySelector('.container'), document.querySelector('.header-crumb')], content)).toEqual([]);
  },
);

test.each([
  ['invite_denied', 'access-invite-required', 'known', 'forbidden-invite-heading', true],
  ['access_lost', 'access-invite-required', 'known', 'forbidden-lost-invite-heading', true],
  ['invite_denied', 'access-not-eligible', 'known', 'forbidden-access-heading', false],
  ['access_lost', 'access-not-eligible', 'known', 'forbidden-lost-heading', false],
  ['invite_denied', 'access-could-not-confirm', 'temporary', 'forbidden-unconfirmed-heading', false],
  ['access_lost', 'access-could-not-confirm', 'inconclusive', 'forbidden-unconfirmed-heading', false],
  ['invite_denied', 'access-invite-required', 'inconclusive', 'forbidden-unconfirmed-heading', false],
] as const)(
  'a %s refusal (%s, %s) says why, in the catalogue',
  async (state, reason, certainty, heading, moderatorNote) => {
    renderAsQqx();
    server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
      state, reason, certainty,
      viewer: state === 'access_lost' ? 'access_lost' : 'refused',
      conversation: {id: 7, slug: 'community-strategy', title: TITLE},
      canModerate: true,
      links: {home: '/', manageInvites: '/admin/conversations/7/invites'},
    }})));
    renderJoin();

    // Catches every refusal reading as a missing invitation: someone whose wiki-based access
    // lapsed, or whose check could not be decided, was told they were not on an invite list.
    await screen.findByRole('heading', {name: `(${heading})`});
    expect(untranslatedCopy([document.querySelector('.container')], [TITLE])).toEqual([]);
    // The note sends an organizer to the invite list, which only helps when an invitation is
    // what is missing.
    expect(screen.queryByText('(forbidden-invite-mod-lead)') !== null).toBe(moderatorNote);
  },
);

// #433: on a wiki-based consultation the entry payload already carries canivote's answer, so
// an account it does not admit meets the refusal on arrival, never the pseudonym form.
test.each([
  ['access-wiki-ineligible', 'known', 'forbidden-access-heading'],
  ['access-could-not-confirm', 'temporary', 'forbidden-unconfirmed-heading'],
  ['access-could-not-confirm', 'inconclusive', 'forbidden-unconfirmed-heading'],
] as const)(
  'a wiki-based refusal (%s, %s) replaces the pseudonym form',
  async (reason, certainty, heading) => {
    renderAsQqx();
    server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
      state: 'invite_denied', viewer: 'refused', reason, certainty,
      conversation: {id: 7, slug: 'community-strategy', title: TITLE},
      canModerate: false,
      links: {home: '/', manageInvites: null},
    }})));
    renderJoin();

    await screen.findByRole('heading', {name: `(${heading})`});
    expect(screen.queryByRole('radiogroup')).toBeNull();
    expect(screen.queryByRole('form')).toBeNull();
    expect(screen.queryByText('(accept-choose-pseudonym)')).toBeNull();
  },
);

test('under qqx, nothing on the invite-only page is English', async () => {
  renderAsQqx();
  server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
    state: 'invite_denied', viewer: 'refused', certainty: 'known', reason: 'access-invite-required',
    conversation: {id: 7, slug: 'community-strategy', title: TITLE},
    canModerate: true,
    links: {home: '/', manageInvites: '/admin/conversations/7/invites'},
  }})));
  renderJoin();
  await screen.findByRole('heading', {name: '(forbidden-invite-heading)'});

  // Catches hardcoded copy, including the moderator note that only an organizer who is
  // locked out of their own invite-only consultation sees.
  expect(untranslatedCopy([document.querySelector('.container')], [TITLE])).toEqual([]);
  expect(document.title).toBe('(forbidden-invite-doc-title)');
});

test.each([
  ['ineligible', 'Extended-confirmed editors'],
  ['unavailable', 'Extended-confirmed editors'],
  ['ineligible', null],
] as const)(
  'under qqx, nothing on the not-eligible page is English (%s, label: %s)',
  async (status, eligibilityLabel) => {
    renderAsQqx();
    serveJoinEntry({}, {eligibilityLabel});
    serveEligibilityRefusal(status);
    renderJoin();
    await submitJoin();
    await screen.findByRole('heading', {name: '(forbidden-elig-heading)'});

    // Catches hardcoded copy on the page a refused participant is left on, and the API's own
    // English message being rendered in place of the catalogue's reason. The unlabelled row
    // reaches the sentence shown when the organizer configured no label, which is a different
    // message from the one with the label in it.
    expect(untranslatedCopy([document.querySelector('.container')], eligibilityLabel ? [eligibilityLabel] : [])).toEqual([]);
    expect(document.title).toBe(`(forbidden-elig-doc-title: ${TITLE})`);
  },
);

function serveVoucherSession() {
  server.use(http.get(url('/api/v1/session'), () => HttpResponse.json({data: {
    state: 'voucher',
    user: null,
    capabilities: {administerSite: false},
    csrfToken: 'test-csrf-token',
    developerLogins: [],
    gitVersion: 'test-version',
    locales: {current: 'en', available: [{code: 'en', name: 'English'}]},
    links: {login: '/login', logout: '/logout'},
  }})));
}

test('a voucher account can join, without Wikimedia notification options', async () => {
  serveVoucherSession();
  serveJoinEntry({emailable: false});
  renderJoin();
  await joinForm();

  // Catches the join screen bouncing a voucher account to the Wikimedia login, and catches it
  // offering an email or talk page the account does not have.
  expect(screen.queryByRole('checkbox', {name: testMessages['accept-notify-talk']!})).toBeNull();
  expect(screen.queryByRole('heading', {name: testMessages['accept-notify-heading']!})).toBeNull();
  expect(screen.queryByRole('link', {name: /Check your email settings/})).toBeNull();
  // The header names the account kind where a username would be, and still offers log out.
  expect(screen.getByText(testMessages['base-single-consultation-account']!)).toBeVisible();
  expect(screen.getByRole('button', {name: testMessages['base-log-out']!})).toBeVisible();
});

test('a code account is told on the join step that the link or code is its credential (#412)', async () => {
  serveVoucherSession();
  serveJoinEntry({emailable: false});
  renderJoin();
  await joinForm();
  expect(document.getElementById('accept-voucher-credential')).toHaveTextContent(testMessages['accept-voucher-credential']!);
});

test('a code account gets the code-account variants of the join text, not the Wikimedia wording', async () => {
  serveVoucherSession();
  serveJoinEntry({emailable: false});
  renderJoin();
  await joinForm();
  expect(screen.getByText(testMessages['accept-privacy-summary-voucher']!)).toBeVisible();
  expect(screen.getByText(testMessages['accept-consent-voucher']!)).toBeVisible();
  expect(screen.getByText(testMessages['accept-pseudonym-help-voucher']!)).toBeVisible();
  expect(screen.queryByText(testMessages['accept-privacy-summary']!)).toBeNull();
  expect(screen.queryByText(testMessages['accept-consent']!)).toBeNull();
  expect(screen.queryByText(testMessages['accept-pseudonym-help']!)).toBeNull();
});

test('a Wikimedia account gets the Wikimedia join text, not the code-account variants', async () => {
  serveJoinEntry({emailable: true});
  renderJoin();
  await joinForm();
  expect(screen.getByText(testMessages['accept-privacy-summary']!)).toBeVisible();
  expect(screen.getByText(testMessages['accept-consent']!)).toBeVisible();
  expect(screen.getByText(testMessages['accept-pseudonym-help']!)).toBeVisible();
  expect(screen.queryByText(testMessages['accept-privacy-summary-voucher']!)).toBeNull();
  expect(screen.queryByText(testMessages['accept-consent-voucher']!)).toBeNull();
  expect(screen.queryByText(testMessages['accept-pseudonym-help-voucher']!)).toBeNull();
});

test('under qqx, nothing on the join screen is English for a code account, and it shows the code-account keys', async () => {
  renderAsQqx();
  serveVoucherSession();
  serveJoinEntry({emailable: false});
  renderJoin();
  await joinForm();

  // Catches copy hardcoded in a branch only a code account reaches, and a code account being
  // given a base key where its variant exists. The consent label must name the key the server
  // records for a code account (#517, services/participations.py).
  const content = [TITLE, DESCRIPTION, PSEUDONYM, 'bright-fox', 'steady-heron'];
  expect(untranslatedCopy([document.querySelector('.container'), document.querySelector('.header-crumb')], content)).toEqual([]);
  expect(document.getElementById('consent-label')!.textContent).toBe('(accept-consent-voucher)');
  expect(document.getElementById('pseudonym-help')!.textContent).toBe('(accept-pseudonym-help-voucher)');
  const text = document.getElementById('accept-privacy-note')!.textContent!;
  expect(text).toContain('(accept-privacy-summary-voucher)');
  expect(text).not.toContain('(accept-privacy-summary)');
});

test('a Wikimedia account gets no code-credential line on the join step', async () => {
  serveJoinEntry({emailable: true});
  renderJoin();
  await joinForm();
  expect(document.getElementById('accept-voucher-credential')).toBeNull();
});

/** The join POST's own refusal (#406 part b): the access check runs again there, and a
 *  verdict that went stale since the entry page loaded can refuse with `access_required`. */
function serveJoinAccessRefusal(details: Record<string, unknown>) {
  server.use(http.post(PARTICIPATION_URL, () => HttpResponse.json({error: {
    code: 'access_required',
    message: 'Access to this consultation is required.',
    details: {
      slug: 'community-strategy', title: TITLE, gatingType: 'wiki_based',
      viewer: 'refused', certainty: 'known', reason: 'access-wiki-ineligible',
      loginOptions: [], sharedResults: [], ...details,
    },
  }}, {status: 403})));
}

test.each([
  ['known', 'access-wiki-ineligible', 'forbidden-access-heading'],
  ['temporary', 'access-could-not-confirm', 'forbidden-unconfirmed-heading'],
] as const)('a join refused with access_required (%s) shows the refusal page, focused', async (certainty, reason, heading) => {
  serveJoinEntry();
  serveJoinAccessRefusal({certainty, reason});
  renderJoin();

  await submitJoin();

  const h1 = await screen.findByRole('heading', {name: testMessages[heading]!}, {timeout: 10_000});
  await waitFor(() => expect(h1).toHaveFocus());
  expect(document.getElementById('accept-form')).toBeNull();
  expect(screen.queryByText(testMessages['accept-err-join']!)).toBeNull();
});

test('after a refused join the entry page is read again and lists the rules not met, focused on the heading', async () => {
  renderAsQqx();
  // The entry read answers "join" until the POST refuses; from then on it is the refusal,
  // with the rule detail the POST's error does not carry.
  let refused = false;
  const reads: boolean[] = [];
  server.use(
    http.get(ENTRY_URL, () => {
      reads.push(refused);
      return HttpResponse.json({data: refused ? {
        state: 'invite_denied', viewer: 'refused', reason: 'access-wiki-ineligible', certainty: 'known',
        conversation: {id: 7, slug: 'community-strategy', title: TITLE},
        sharedResults: [], canModerate: false,
        links: {home: '/', manageInvites: null},
        eligibility: {outcome: 'not_eligible', rules: [JOIN_REFUSAL_RULE], retryAt: null, checksAgain: true},
      } : {
        state: 'join',
        conversation: {id: 7, slug: 'community-strategy', title: TITLE, descriptionHtml: '', eligibilityLabel: null},
        pseudonyms: [PSEUDONYM], emailable: true,
        reveal: {cooldownDays: 30, windowEndDays: 60},
        links: {home: '/', conversation: '/c/community-strategy'},
      }});
    }),
    http.post(PARTICIPATION_URL, () => {
      refused = true;
      return HttpResponse.json({error: {
        code: 'access_required', message: 'Access to this consultation is required.',
        details: {
          slug: 'community-strategy', title: TITLE, gatingType: 'wiki_based', viewer: 'refused',
          certainty: 'known', reason: 'access-wiki-ineligible', loginOptions: [], sharedResults: [],
        },
      }}, {status: 403});
    }),
  );
  renderJoin();

  await submitJoin();

  await waitFor(() => expect(document.querySelectorAll('#refusal-rules li')).toHaveLength(1), {timeout: 10_000});
  expect(reads).toEqual([false, true]);
  expect(document.querySelector('.container')!.textContent).toContain('(forbidden-elig-rules-not-met');
  const heading = screen.getByRole('heading', {name: '(forbidden-access-heading)'});
  await waitFor(() => expect(heading).toHaveFocus());
  expect(document.getElementById('accept-form')).toBeNull();
});

const JOIN_REFUSAL_RULE = {metric: 'edit_count', wiki: 'nl.wikipedia.org', operator: 'more_than', value: 100};

// #529: a wiki-based refusal says which rule was not met (or could not be measured), that no
// account was found, or that the check did not answer, and when it can run again.
const WIKI = 'nl.wikipedia.org';
const EDITS_RULE = {metric: 'edit_count', wiki: WIKI, operator: 'more_than', value: 100};
const BLOCKED_RULE = {metric: 'is_blocked', wiki: WIKI, operator: 'is', value: false};

function serveWikiRefusal(eligibility: Record<string, unknown>, overrides: Record<string, unknown> = {}) {
  const requests: string[] = [];
  server.use(http.get(ENTRY_URL, ({request}) => {
    requests.push(request.url);
    return HttpResponse.json({data: {
      state: 'invite_denied', viewer: 'refused', reason: 'access-wiki-ineligible', certainty: 'known',
      conversation: {id: 7, slug: 'community-strategy', title: TITLE},
      canModerate: false,
      links: {home: '/', manageInvites: null},
      eligibility: {rules: null, retryAt: null, checksAgain: true, ...eligibility},
      ...overrides,
    }});
  }));
  return requests;
}

const INCONCLUSIVE = {reason: 'access-could-not-confirm', certainty: 'inconclusive'};
const TEMPORARY = {reason: 'access-could-not-confirm', certainty: 'temporary'};

test.each([
  ['not_eligible', [EDITS_RULE, BLOCKED_RULE], {}, 'forbidden-access-heading', 'forbidden-elig-rules-not-met',
    ['admin-policy-rule-edits-more-than', 'admin-policy-rule-not-blocked']],
  ['no_account', null, {}, 'forbidden-access-heading', 'forbidden-elig-no-account', []],
  ['indeterminate', [EDITS_RULE], INCONCLUSIVE, 'forbidden-unconfirmed-heading', 'forbidden-elig-rules-unmeasured',
    ['admin-policy-rule-edits-more-than']],
  ['unavailable', null, TEMPORARY, 'forbidden-unconfirmed-heading', 'forbidden-elig-no-answer', []],
  // Rules the server could not pair with the policy: the general copy, never a guess.
  ['not_eligible', null, {}, 'forbidden-access-heading', 'forbidden-access-body', []],
  ['indeterminate', null, INCONCLUSIVE, 'forbidden-unconfirmed-heading', 'forbidden-unconfirmed-inconclusive', []],
] as const)(
  'a wiki-based %s refusal (rules: %j) says it in the catalogue',
  async (outcome, rules, overrides, heading, body, ruleKeys) => {
    renderAsQqx();
    serveWikiRefusal({outcome, rules}, overrides);
    renderJoin();

    await screen.findByRole('heading', {name: `(${heading})`});
    const container = document.querySelector('.container')!;
    expect(container.textContent).toContain(`(${body}`);
    const listed = Array.from(document.querySelectorAll('#refusal-rules li')).map((item) => item.textContent ?? '');
    expect(listed.map((text) => /^\(([a-z0-9-]+)/.exec(text)?.[1])).toEqual(ruleKeys);
    expect(untranslatedCopy([container], [TITLE, WIKI])).toEqual([]);
    // Try again belongs to a check that did not answer or could not decide, never to a "no".
    expect(screen.queryByRole('button', {name: '(forbidden-elig-try-again)'}) !== null)
      .toBe(body === 'forbidden-elig-no-answer' || body === 'forbidden-elig-rules-unmeasured');
  },
);

test('a rule list names the count it lists, for PLURAL', async () => {
  renderAsQqx();
  serveWikiRefusal({outcome: 'not_eligible', rules: [EDITS_RULE, BLOCKED_RULE]});
  renderJoin();
  await screen.findByRole('heading', {name: '(forbidden-access-heading)'});
  expect(document.querySelector('.container')!.textContent).toContain(`(forbidden-elig-rules-not-met: ${TITLE}, 2)`);
});

test('a rule this site has no words for is one generic line, not its raw code (S7)', async () => {
  renderAsQqx();
  const unknown = {metric: 'some_future_metric', wiki: WIKI, operator: 'at_least', value: 3};
  serveWikiRefusal({outcome: 'not_eligible', rules: [EDITS_RULE, unknown]});
  renderJoin();

  await screen.findByRole('heading', {name: '(forbidden-access-heading)'});
  const listed = Array.from(document.querySelectorAll('#refusal-rules li')).map((item) => item.textContent ?? '');
  expect(listed.map((text) => /^\(([a-z0-9-]+)/.exec(text)?.[1]))
    .toEqual(['admin-policy-rule-edits-more-than', 'forbidden-elig-rule-unknown']);
  expect(document.querySelector('#refusal-rules code')).toBeNull();
  expect(document.querySelector('.container')!.textContent).not.toContain('some_future_metric');
});

test('Try again loads the entry page again', async () => {
  renderAsQqx();
  const requests = serveWikiRefusal({outcome: 'unavailable'}, TEMPORARY);
  renderJoin();
  const button = await screen.findByRole('button', {name: '(forbidden-elig-try-again)'});
  expect(button).toBeEnabled();
  expect(requests).toHaveLength(1);

  fireEvent.click(button);

  await waitFor(() => expect(requests).toHaveLength(2));
});

test('while the check has to wait, the page says how long and Try again waits too', async () => {
  renderAsQqx();
  const retryAt = new Date(Date.now() + 90_000).toISOString();
  const requests = serveWikiRefusal({outcome: 'unavailable', retryAt}, TEMPORARY);
  renderJoin();

  const button = await screen.findByRole('button', {name: '(forbidden-elig-try-again)'});
  // Unavailable but not `disabled`: it stays in the tab order, and says why it waits.
  expect(button).toBeEnabled();
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).toHaveAccessibleDescription('(forbidden-elig-retry-in: 2)');
  expect(document.getElementById('refusal-retry-in')?.textContent).toBe('(forbidden-elig-retry-in: 2)');
  fireEvent.click(button);
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(requests).toHaveLength(1);
});

test('after Try again loads the page again, focus is on the heading', async () => {
  renderAsQqx();
  const requests = serveWikiRefusal({outcome: 'unavailable'}, TEMPORARY);
  renderJoin();
  const button = await screen.findByRole('button', {name: '(forbidden-elig-try-again)'});
  button.focus();

  fireEvent.click(button);

  // While the page loads again the button keeps focus (it is never `disabled`).
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(document.activeElement).toBe(button);
  await waitFor(() => expect(requests).toHaveLength(2));
  await waitFor(() => expect(screen.getByRole('heading', {name: '(forbidden-unconfirmed-heading)'})).toHaveFocus());
});

test('a check that could not decide offers Try again once its wait is over', async () => {
  renderAsQqx();
  const retryAt = new Date(Date.now() + 5 * 60_000).toISOString();
  serveWikiRefusal({outcome: 'indeterminate', rules: [EDITS_RULE], retryAt}, INCONCLUSIVE);
  renderJoin();

  const button = await screen.findByRole('button', {name: '(forbidden-elig-try-again)'});
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(document.getElementById('refusal-retry-in')?.textContent).toBe('(forbidden-elig-retry-in: 5)');
});

test.each([
  ['not_eligible', [EDITS_RULE]],
  ['no_account', null],
] as const)('a %s refusal says when the check runs again, names no action, and has no Try again', async (outcome, rules) => {
  renderAsQqx();
  const retryAt = new Date(Date.now() + 30 * 60_000).toISOString();
  serveWikiRefusal({outcome, rules, retryAt});
  renderJoin();

  await screen.findByRole('heading', {name: '(forbidden-access-heading)'});
  expect(document.getElementById('refusal-retry-in')?.textContent).toBe('(forbidden-elig-check-again-in: 30)');
  expect(screen.queryByRole('button', {name: '(forbidden-elig-try-again)'})).toBeNull();
});

test.each([
  ['not_eligible', [EDITS_RULE], 'forbidden-elig-rules-not-met'],
  ['no_account', null, 'forbidden-elig-no-account'],
] as const)('someone who took part before reads the lost heading for a %s refusal', async (outcome, rules, body) => {
  renderAsQqx();
  serveWikiRefusal({outcome, rules}, {state: 'access_lost', viewer: 'access_lost'});
  renderJoin();

  await screen.findByRole('heading', {name: '(forbidden-lost-heading)'});
  expect(document.querySelector('.container')!.textContent).toContain(`(${body}`);
});

test('when no check can run, the entry page says so and offers nothing to try (S10)', async () => {
  renderAsQqx();
  server.use(http.get(ENTRY_URL, () => HttpResponse.json({data: {
    state: 'invite_denied', viewer: 'refused', reason: 'access-check-not-running', certainty: 'temporary',
    conversation: {id: 7, slug: 'community-strategy', title: TITLE},
    sharedResults: [], canModerate: false,
    links: {home: '/', manageInvites: null},
  }})));
  renderJoin();

  await screen.findByRole('heading', {name: '(forbidden-unconfirmed-heading)'});
  const container = document.querySelector('.container')!;
  expect(container.textContent).toContain(`(forbidden-elig-no-check: ${TITLE})`);
  // Not "did not answer just now" / "try again in a few minutes": no later visit asks.
  expect(container.textContent).not.toContain('(forbidden-unconfirmed-temporary');
  expect(container.textContent).not.toContain('(forbidden-elig-no-answer');
  expect(document.getElementById('refusal-retry-in')).toBeNull();
  expect(screen.queryByRole('button', {name: '(forbidden-elig-try-again)'})).toBeNull();
  expect(screen.queryByRole('link', {name: '(forbidden-unchecked-link)'})).toBeNull();
  expect(untranslatedCopy([container], [TITLE])).toEqual([]);
});

test.each([
  ['indeterminate', [EDITS_RULE], INCONCLUSIVE, 'forbidden-elig-rules-unmeasured'],
  ['not_eligible', [EDITS_RULE], {}, 'forbidden-elig-rules-not-met'],
] as const)('when no later visit can run the check, a %s refusal keeps its copy but offers no Try again', async (outcome, rules, overrides, body) => {
  renderAsQqx();
  serveWikiRefusal({outcome, rules, checksAgain: false}, overrides);
  renderJoin();

  await screen.findByRole('heading');
  expect(document.querySelector('.container')!.textContent).toContain(`(${body}`);
  expect(document.querySelectorAll('#refusal-rules li')).toHaveLength(rules ? rules.length : 0);
  expect(document.getElementById('refusal-retry-in')).toBeNull();
  expect(screen.queryByRole('button', {name: '(forbidden-elig-try-again)'})).toBeNull();
});
