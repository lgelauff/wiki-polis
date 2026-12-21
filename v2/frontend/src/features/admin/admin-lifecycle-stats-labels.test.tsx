import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {AdminLifecyclePage} from './admin-lifecycle-page';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {server} from '../../test/server';

type Lifecycle = components['schemas']['AdminLifecycle'];
type Group = Lifecycle['statistics']['groups'][number];

/** The Overview's phase statistics under ?uselang=qqx (#454). Every label on them comes from
 *  the catalogue, so under qqx each one is a message key: none is the server's English. No
 *  test here reads the English wording. */

const LIFECYCLE_URL = new URL('/api/v1/admin/conversations/7', globalThis.location.origin).toString();

/** Advanced mode, two phases on at once: each group carries its phase name. */
function lifecycle(groups: Group[]): Lifecycle {
  return {
    conversation: {id: 7, slug: 'community-strategy', title: 'Community strategy', accessPolicy: 'public', status: 'active', publication: 'not_applicable', closedAt: null, identityReveal: null},
    operator: {roleLabel: 'Global admin'},
    phase: {linear: false, currentIndex: 1, activeKeys: groups.map((group) => group.key), steps: [
      {key: 'preparation', label: 'Preparation', effect: 'x', state: 'completed'},
      {key: 'submission', label: 'Explore', effect: 'x', state: 'current'},
    ], transition: null, phase6Setup: null, advancedControls: []},
    schedule: {canSchedule: false, scheduledAt: null, targetKey: null, targetLabel: null, frozen: false},
    publicationReadiness: {windowOpen: false, earlyClose: null, preconditions: []},
    statistics: {upstreamUnavailable: false, groups, informedVoting: null},
    counts: {participants: 12, openFlags: 0, featuredStatements: 4},
    capabilities: {advancePhase: false, pause: false, publish: false, editSettings: false, useAdvancedPhases: false, initializePhase6: false, archive: false, previewReport: false},
    links: {self: '/api/v1/admin/conversations/7', participantView: '/c/community-strategy', moderation: '/admin/conversations/7/flags', statements: '/admin/conversations/7/statements', settings: '/admin/conversations/7/settings', termination: '/admin/conversations/7/termination'},
  };
}

async function renderQqx(payload: Lifecycle) {
  server.use(http.get(LIFECYCLE_URL, () => HttpResponse.json({data: payload})));
  const view = render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <Suspense fallback={null}>
          <MessageProvider locale="qqx"><AdminLifecyclePage conversationId={7} csrfToken="test-csrf-token" /></MessageProvider>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findAllByRole('definition', {}, {timeout: 10_000});
  return view.container;
}

/** A tile the old contract could send: English label, no identifier. */
const plainTile = {value: 3, label: 'contributors', unit: null, note: null} as unknown as Group['tiles'][number];

test('under qqx the phase group names are message keys, not the server English', async () => {
  const container = await renderQqx(lifecycle([
    {key: 'submission', label: 'Explore', tiles: [plainTile]},
    {key: 'argument_mapping', label: 'Arguments', tiles: [plainTile]},
  ]));
  const names = [...container.querySelectorAll('.phase-stats-group-label')].map((node) => node.textContent);
  expect(names).toHaveLength(2);
  for (const name of names) expect(name).toMatch(/^\(.+\)$/);
});
