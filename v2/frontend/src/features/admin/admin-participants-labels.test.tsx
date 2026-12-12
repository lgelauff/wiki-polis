import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminParticipantsPage} from './admin-participants-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {testMessages} from '../../test/handlers';
import {server} from '../../test/server';

/** Participants on a wiki-based consultation (#406 part e): the labels the roster sends
 *  an organizer or a site admin show beside the name, with the rules not met and the day
 *  of the check as facts; a row the roster sends no eligibility for shows none of it. */

type Participant = components['schemas']['AdminParticipant'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const PEOPLE_URL = url('/api/v1/admin/conversations/7/participants');

function person(id: number, name: string, eligibility?: Participant['eligibility']): Participant {
  return {
    participantId: id, username: name, pseudonym: `pseudonym-${id}`, statementProgress: null,
    arguments: {submitted: 0, prioritized: 0}, lastEngagementAt: null, canWithdrawAccess: false,
    access: {banned: false, changedAt: null, summary: null},
    ...(eligibility ? {eligibility} : {}),
  };
}

function serve(participants: Participant[]) {
  server.use(http.get(PEOPLE_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    participants,
    dataAvailability: {statementProgress: true},
    capabilities: {setParticipantAccess: true},
    links: {self: PEOPLE_URL, conversation: '/admin/conversations/7'},
  }})));
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/admin/conversations/7/content/participants']}>
        <Suspense fallback={null}>
          <MessageProvider locale="en">
            <AdminParticipantsPage conversationId={7} csrfToken="t" />
          </MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function rowOf(name: string): Promise<HTMLElement> {
  const button = await screen.findByRole('button', {name: new RegExp(`— ${name}$`)}, {timeout: 10_000});
  return button.closest('li')!;
}

const labelsIn = (row: HTMLElement) => [...row.querySelectorAll<HTMLElement>('[data-eligibility-label]')];

test('each label the roster sends shows beside the name, in the order sent', async () => {
  serve([
    person(31, 'Synthetic-A', {labels: ['invited', 'eligible'], rulesNotMet: null, checkedOn: '2026-12-01'}),
    person(32, 'Synthetic-B', {labels: ['invited'], rulesNotMet: null, checkedOn: null}),
    person(33, 'Synthetic-C', {labels: [], rulesNotMet: null, checkedOn: null}),
  ]);

  const both = labelsIn(await rowOf('Synthetic-A'));
  expect(both.map((label) => label.dataset.eligibilityLabel)).toEqual(['invited', 'eligible']);
  expect(both[0]).toHaveTextContent(testMessages['participants-label-invited']!);
  expect(both[1]).toHaveTextContent(testMessages['participants-label-eligible']!);
  expect(both[0]).toHaveClass('admin-row__suffix');
  expect(both[0]!.closest('.admin-row__text')).not.toBeNull();

  expect(labelsIn(await rowOf('Synthetic-B')).map((label) => label.dataset.eligibilityLabel))
    .toEqual(['invited']);
  expect(labelsIn(await rowOf('Synthetic-C'))).toHaveLength(0);
});

test('"No longer eligible" names the rules not met and the day of the check', async () => {
  serve([person(31, 'Synthetic-A', {
    labels: ['no_longer_eligible'],
    rulesNotMet: [
      {metric: 'is_blocked', operator: 'is', value: false, wiki: 'nl.wikipedia.org'},
      // No words for this rule in the console: shown as canivote wrote it, never dropped.
      {metric: 'a_new_metric', operator: 'at_least', value: 3},
    ],
    checkedOn: '2026-12-01',
  })]);

  const row = await rowOf('Synthetic-A');
  expect(labelsIn(row)).toHaveLength(1);
  expect(labelsIn(row)[0]).toHaveTextContent(testMessages['participants-label-no-longer-eligible']!);

  const rules = row.querySelector<HTMLElement>('[data-eligibility="rules-not-met"]')!;
  expect(rules.querySelector('dt')).toHaveTextContent(testMessages['participants-th-rules-not-met']!);
  const items = [...rules.querySelectorAll('li')];
  expect(items).toHaveLength(2);
  expect(items[0]).toHaveTextContent(
    testMessages['admin-policy-rule-not-blocked']!.replace('$1', 'nl.wikipedia.org'));
  expect(items[1]!.querySelector('code')).toHaveTextContent('a_new_metric at_least 3');

  const check = row.querySelector<HTMLElement>('[data-eligibility="last-check"]')!;
  expect(check.querySelector('dt')).toHaveTextContent(testMessages['participants-th-last-check']!);
  const day = check.querySelector('time')!;
  expect(day).toHaveAttribute('datetime', '2026-12-01');
  // A day only: no time of day on hover either.
  expect(day).not.toHaveAttribute('title');
});

test('without rules to name, only the day of the check is a fact', async () => {
  serve([person(31, 'Synthetic-A', {
    labels: ['eligible'], rulesNotMet: null, checkedOn: '2026-12-01',
  })]);

  const row = await rowOf('Synthetic-A');
  expect(row.querySelector('[data-eligibility="rules-not-met"]')).toBeNull();
  expect(row.querySelector('[data-eligibility="last-check"] time')).not.toBeNull();
});

test('a row the roster sends no eligibility for shows no label and no check', async () => {
  // What a moderator gets on every consultation, and everyone on one without wiki-based access.
  serve([{...person(31, 'unused'), username: null, pseudonym: 'blue-heron'}]);

  const row = await rowOf('blue-heron');
  expect(labelsIn(row)).toHaveLength(0);
  expect(row.querySelector('[data-eligibility]')).toBeNull();
});
