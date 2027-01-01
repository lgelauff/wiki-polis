import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {beforeEach, expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';
import {server} from '../../test/server';

type Reasons = components['schemas']['ReasonList'];
type Reason = components['schemas']['ReasonItem'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const BASE = '/api/v1/conversations/community-strategy';
const text = (key: string) => testMessages[key]!;
const STATEMENTS = ['Meet online.', 'Translate first.'];
const BODIES = ['No travel costs.', 'More time zones.', 'Less contact.', 'Hidden one.'];

function reason(id: number, body: string, overrides: Partial<Reason> = {}): Reason {
  return {id, body, own: false, selected: false, hidden: false,
    capabilities: {tick: true, flag: true, moderate: false}, ...overrides};
}

function list(): Reasons {
  return {
    conversationId: 7, slug: 'community-strategy', title: 'Community strategy', pseudonym: 'quiet-otter',
    progress: {completed: 0, total: 2, allDone: false, currentFeaturedStatementId: 8},
    featuredStatements: [
      {id: 8, statement: {id: 12, text: STATEMENTS[0]!}, complete: false, sides: {
        pro: {canAdd: true, reasons: [reason(91, BODIES[0]!), reason(92, BODIES[1]!, {own: true})]},
        con: {canAdd: true, reasons: [reason(93, BODIES[2]!)]},
      }},
      {id: 9, statement: {id: 13, text: STATEMENTS[1]!}, complete: false, sides: {
        pro: {canAdd: true, reasons: []},
        con: {canAdd: false, reasons: []},
      }},
    ],
    links: {self: `${BASE}/reasons`, about: '/c/community-strategy/about', conversation: '/c/community-strategy'},
  };
}

/** What the server holds, and how often the page read it. */
let data: Reasons;
let reads: number;

beforeEach(() => {
  data = list();
  reads = 0;
  server.use(
    http.get(url(`${BASE}/workspace`), async () => HttpResponse.json({data: {
      slug: 'community-strategy', title: 'Community strategy', space: 'real', status: 'open',
      descriptionHtml: null, outroHtml: null, viewer: {state: 'participant', pseudonym: 'quiet-otter'},
      spaceWarning: null, scheduledTransition: null, cleanup: false, argumentsVersion: 'beta',
      tabs: [{key: 'arguments', label: 'Arguments', dataHref: `${BASE}/reasons`}], defaultTab: 'arguments',
      reveal: null, practiceConsent: null, accessLost: null,
      statementContribution: {unlockAfter: 10, quota: 3, used: 0},
      capabilities: {participate: true, moderate: false},
      links: {self: `${BASE}/workspace`, conversation: '/c/community-strategy', about: '/c/community-strategy/about', join: '/c/community-strategy/join'},
    }})),
    http.get(url(`${BASE}/reasons`), () => {
      reads += 1;
      return HttpResponse.json({data});
    }),
  );
});

async function open() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/conversations/community-strategy/arguments']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByText(STATEMENTS[0]!, {}, {timeout: 10_000});
}

const panel = (id: number) => within(document.getElementById(`fs-${id}`)!);
/** The line under the lists; the flag forms have status regions of their own. */
const status = (id: number) => document.querySelector<HTMLElement>(`#fs-${id} .reasons-done [role="status"]`);
const bodies = () => [...document.querySelectorAll('#fs-8 .at-col--for .at-card-text')].map((node) => node.textContent);

test('both sides are open at once, in the order the server sends, without any number of ticks', async () => {
  await open();
  expect(bodies()).toEqual([BODIES[0], BODIES[1]]);
  const boxes = panel(8).getAllByRole('checkbox');
  expect(boxes).toHaveLength(3);
  for (const box of boxes) expect(box).toBeEnabled();
  // Every reason names its own box, and the question comes with each group.
  expect(panel(8).getByRole('checkbox', {name: BODIES[2]!})).not.toBeChecked();
  expect(panel(8).getByRole('group', {name: `${text('conv-reasons-question')} ${text('conv-arg-col-against')}`})).toBeInTheDocument();
  expect(document.querySelector('#fs-8 .at-cols')!.textContent).not.toMatch(/\d/);
});

test('a tick is stored, keeps the list in place and finishes the statement; it can be taken back', async () => {
  const sent: unknown[] = [];
  server.use(http.put(url(`${BASE}/reasons/92`), async ({request}) => {
    const {selected} = await request.json() as {selected: boolean};
    sent.push(selected);
    return HttpResponse.json({data: {reasonId: 92, selected, statementComplete: selected}});
  }));
  await open();
  const box = () => panel(8).getByRole('checkbox', {name: BODIES[1]!});
  fireEvent.click(box());
  await waitFor(() => expect(status(8)).toHaveTextContent(text('conv-reasons-statement-done')));
  expect(box()).toBeChecked();
  expect(panel(8).queryByRole('button', {name: text('conv-reasons-done')})).toBeNull();
  fireEvent.click(box());
  await panel(8).findByRole('button', {name: text('conv-reasons-done')});
  expect(box()).not.toBeChecked();
  expect(sent).toEqual([true, false]);
  expect(bodies()).toEqual([BODIES[0], BODIES[1]]);
  expect(reads).toBe(1);
});

test('a refused tick goes back and says so', async () => {
  server.use(http.put(url(`${BASE}/reasons/91`), () => HttpResponse.json(
    {error: {code: 'server_error', message: 'no'}}, {status: 500})));
  await open();
  const box = panel(8).getByRole('checkbox', {name: BODIES[0]!});
  fireEvent.click(box);
  expect(await panel(8).findByRole('alert')).toHaveTextContent(text('conv-arg-save-error'));
  expect(box).not.toBeChecked();
});

test('an empty side invites a reason; after adding, the focus is on the line that replaced the form', async () => {
  server.use(http.post(url(`${BASE}/featured-statements/9/arguments`), async ({request}) => {
    const body = await request.json() as {side: 'pro'; body: string};
    expect(body).toEqual({side: 'pro', body: 'Small wikis wait longest.'});
    data.featuredStatements[1]!.sides.pro = {canAdd: false, reasons: [reason(95, body.body, {own: true})]};
    return HttpResponse.json({data: {featuredStatementId: 9, side: 'pro', status: 'submitted',
      argument: {id: 95, body: body.body, own: true, selected: false, capabilities: {prioritize: false, flag: false}},
      links: {arguments: `${BASE}/reasons`}}}, {status: 201});
  }));
  await open();
  fireEvent.click(panel(8).getByRole('button', {name: text('conv-nav-next-aria')}));
  expect(panel(9).getByText(text('conv-reasons-empty-for'))).toBeInTheDocument();
  // The other side already has this person's (hidden) reason: nothing to invite there.
  expect(panel(9).queryByText(text('conv-reasons-empty-against'))).toBeNull();

  const add = {name: text('conv-reasons-add-for')};
  const tips = {name: new RegExp(text('conv-arg-tips'))};
  expect(panel(9).queryByRole('link', tips)).toBeNull();
  fireEvent.click(panel(9).getByRole('button', add));
  expect(panel(9).getByRole('textbox', add)).toHaveFocus();
  expect(panel(9).getByRole('link', tips)).toHaveAttribute('href', '/help/arguments');
  expect(panel(9).getByRole('button', {name: text('conv-reasons-submit')})).toBeDisabled();
  fireEvent.click(panel(9).getByRole('button', {name: text('common-cancel')}));
  await waitFor(() => expect(panel(9).getByRole('button', add)).toHaveFocus());

  fireEvent.click(panel(9).getByRole('button', add));
  fireEvent.change(panel(9).getByRole('textbox', add), {target: {value: ' Small wikis wait longest. '}});
  fireEvent.click(panel(9).getByRole('button', {name: text('conv-reasons-submit')}));
  expect(await panel(9).findByRole('checkbox', {name: 'Small wikis wait longest.'})).not.toBeChecked();
  await waitFor(() => expect(document.activeElement).toHaveTextContent(text('conv-reasons-added')));
});

test('Done opens the next open statement, and the last one ends on the closing line', async () => {
  server.use(http.put(url(`${BASE}/featured-statements/:id/reasons-done`), ({params}) => HttpResponse.json(
    {data: {featuredStatementId: Number(params.id), statementComplete: true}})));
  await open();
  fireEvent.click(panel(8).getByRole('button', {name: text('conv-reasons-done')}));
  await waitFor(() => expect(document.getElementById('fs-9')).toHaveFocus());
  expect(document.getElementById('fs-8')).toHaveAttribute('aria-hidden', 'true');
  fireEvent.click(panel(9).getByRole('button', {name: text('conv-reasons-done')}));
  await waitFor(() => expect(status(9)).toHaveFocus());
  expect(status(9)).toHaveTextContent(text('conv-reasons-complete'));
});

test('under qqx, the beta tab carries no English but participant content', async () => {
  data.featuredStatements[0]!.sides.pro.reasons.push(
    reason(94, BODIES[3]!, {hidden: true, capabilities: {tick: false, flag: false, moderate: true}}));
  renderAsQqx();
  await open();
  fireEvent.click(panel(8).getByRole('button', {name: '(conv-reasons-add-against)'}));
  expect(panel(8).getByRole('checkbox', {name: BODIES[3]!})).toBeDisabled();
  expect(untranslatedCopy([document.getElementById('tab-arguments')], [...STATEMENTS, ...BODIES])).toEqual([]);
});
