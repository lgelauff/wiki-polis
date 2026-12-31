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
    labels: [], automaticLabels: {phases: [], sizes: null},
    operator: {roleLabel: 'Global admin'},
    phase: {linear: false, currentIndex: 1, activeKeys: groups.map((group) => group.key), steps: [
      {key: 'preparation', label: 'Preparation', effect: 'x', state: 'completed'},
      {key: 'submission', label: 'Explore', effect: 'x', state: 'current'},
    ], transition: null, phase6Setup: null, advancedControls: []},
    schedule: {canSchedule: false, scheduledAt: null, targetKey: null, targetLabel: null, frozen: false},
    publicationReadiness: {windowOpen: false, earlyClose: null, preconditions: []},
    statistics: {upstreamUnavailable: false, groups, informedVoting: null},
    counts: {participants: 12, openFlags: 0, featuredStatements: 4},
    capabilities: {advancePhase: false, pause: false, publish: false, endParticipation: false, editSettings: false, useAdvancedPhases: false, initializePhase6: false, archive: false, previewReport: false},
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

/** One tile per identifier the server sends (app._phase_tiles), each with its English label. */
const TILES: [string, string, number[], number[] | null][] = [
  ['responded', 'people who responded', [12], null],
  ['votes_cast', 'votes cast', [80], null],
  ['statements', 'statements (2 seed)', [9, 2], null],
  ['avg_votes', 'avg votes / person', [6.5], null],
  ['median_votes', 'median votes / person', [6], null],
  ['featured_selected', 'featured selected', [3], [5]],
  ['candidate_statements', 'candidate statements', [9], null],
  ['responded_explore', 'responded in Explore', [12], null],
  ['featured_statements', 'featured statements', [3], null],
  ['pro_arguments', 'pro arguments', [4], null],
  ['con_arguments', 'con arguments', [2], null],
  ['contributors', 'contributors', [3], null],
  ['rating_arguments', 'rating arguments', [5], null],
  ['statements_seeded', 'statements seeded', [2, 3], null],
  ['voted_this_round', 'voted this round', [4], null],
  ['informed_votes', 'informed votes', [30], null],
];

test('under qqx every tile label and note is a message key, not the server English', async () => {
  const tiles = TILES.map(([key, label, params, noteParams], index) => ({
    key, value: index + 1, label, unit: null, params, noteParams,
    note: noteParams ? `${noteParams[0]} recommended` : null,
  })) as unknown as Group['tiles'];
  const container = await renderQqx(lifecycle([{key: 'submission', label: 'Explore', tiles}]));
  const labels = [...container.querySelectorAll('.phase-stat-label')];
  expect(labels).toHaveLength(TILES.length);
  for (const label of labels) expect(label.firstChild?.textContent).toMatch(/^\(.+\)$/);
  const notes = [...container.querySelectorAll('.phase-stat-note')].map((node) => node.textContent);
  expect(notes).toHaveLength(1);
  for (const note of notes) expect(note).toMatch(/^\(.+\)$/);
});
