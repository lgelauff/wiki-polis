import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen, within} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminParticipantsPage} from './admin-participants-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';

/** Progress in the informed opinion phase (#690): once that phase has opened, each row has
 *  the Explore count and the informed one, each saying which phase it belongs to. */

type Participant = components['schemas']['AdminParticipant'];

const url = (path: string) => new URL(path, globalThis.location.origin).toString();
const PEOPLE_URL = url('/api/v1/admin/conversations/7/participants');

const person: Participant = {
  participantId: 31, username: 'Synthetic-A', pseudonym: 'pseudonym-31',
  statementProgress: {total: 10, voted: 4, remaining: 6},
  informedProgress: {total: 3, voted: 2, remaining: 1},
  arguments: {submitted: 0, prioritized: 0}, lastEngagementAt: null, canWithdrawAccess: false,
  access: {banned: false, changedAt: null, summary: null},
};

function serve(informedStarted: boolean) {
  server.use(http.get(PEOPLE_URL, () => HttpResponse.json({data: {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy'},
    participants: [informedStarted ? person : {...person, informedProgress: null}],
    dataAvailability: {statementProgress: true, informedProgress: true},
    informedStarted,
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

async function row(): Promise<HTMLElement> {
  const button = await screen.findByRole('button', {name: /— Synthetic-A$/}, {timeout: 10_000});
  return button.closest('li')!;
}

/** The facts of a row as label → value pairs. */
function facts(item: HTMLElement): [string, string][] {
  return [...within(item).getAllByRole('term')].map((term) => [
    term.textContent ?? '', term.nextElementSibling?.textContent ?? '',
  ]);
}

test('once the informed phase has opened, both counts show and say their phase', async () => {
  serve(true);
  const pairs = facts(await row());
  expect(pairs.slice(0, 4).map(([, value]) => value)).toEqual(['4 / 10', '6', '2 / 3', '1']);
  // Four different labels: the two phases are told apart.
  expect(new Set(pairs.slice(0, 4).map(([label]) => label)).size).toBe(4);
  expect((await row()).querySelectorAll('[data-phase="informed"]')).toHaveLength(2);
});

test('before the informed phase the list shows the Explore counts only', async () => {
  serve(false);
  const item = await row();
  expect(item.querySelectorAll('[data-phase="informed"]')).toHaveLength(0);
  expect(facts(item).slice(0, 2).map(([, value]) => value)).toEqual(['4 / 10', '6']);
});
