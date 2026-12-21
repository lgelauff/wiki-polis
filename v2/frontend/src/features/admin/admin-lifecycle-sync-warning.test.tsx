import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {http, HttpResponse} from 'msw';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {phaseAdvanceFixture} from '../../test/handlers';
import {server} from '../../test/server';
import {phaseTransitionToast} from './admin-lifecycle-page';

const PHASE_URL = new URL(
  '/api/v1/admin/conversations/7/phase', globalThis.location.origin,
).toString();

function renderLifecycle() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7']}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

async function advance() {
  // The admin route module is lazily imported; a cold test file routinely needs more
  // than testing-library's 1s default before the console paints.
  await screen.findByRole('heading', {name: 'Community strategy'}, {timeout: 10_000});
  fireEvent.click(screen.getByRole('checkbox', {name: /statement set and introduction/}));
  fireEvent.click(screen.getByRole('button', {name: 'Move on to Explore →'}));
}

test('a failed Polis visibility sync reaches the operator as an alert, not a success', async () => {
  server.use(http.put(PHASE_URL, () => HttpResponse.json({
    data: phaseAdvanceFixture({visibilitySynced: false}),
  })));
  renderLifecycle();

  await advance();

  const toast = (await screen.findByText(/Phase moved, but updating results visibility/)).closest('.toast');
  expect(toast).toHaveTextContent(
    'Phase moved, but updating results visibility in Polis failed.',
  );
  expect(toast).toHaveTextContent('Moved to: Explore.');
  expect(toast).toHaveClass('toast--error');
  expect(toast).not.toHaveClass('toast--success');
  // Read out as an alert, through the console's assertive region.
  expect(document.querySelector('[aria-live="assertive"]')).toHaveTextContent(
    'Phase moved, but updating results visibility in Polis failed.',
  );
});

test('a healthy phase move confirms as a success toast, never an alert', async () => {
  renderLifecycle();

  await advance();

  const toast = await screen.findByText('Moved to: Explore.');
  expect(toast.closest('.toast')).toHaveClass('toast--success');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(document.querySelector('[aria-live="assertive"]')).toBeEmptyDOMElement();
  expect(document.querySelector('[aria-live="polite"]')).toHaveTextContent('Moved to: Explore.');
});

test('phaseTransitionToast keeps the worst severity and the server ordering', () => {
  // Severity must follow the receipt, not the copy, so this stub returns catalogue-shaped
  // English without going near a provider.
  const msg = (key: string, ...params: (string | number)[]) => ({
    'flash-move-sync-failed': 'Phase moved, but updating results visibility in Polis failed.',
    'flash-moved-to': `Moved to: ${String(params[0])}.`,
    // The phase name is now resolved from targetKey through the catalogue rather than
    // taken from the server's targetLabel, so the stub has to carry it.
    'phase-label-submission': 'Explore',
  }[key] ?? key);
  const base = {
    sourceKey: 'preparation', targetKey: 'submission', targetLabel: 'Explore',
    phase6Created: false, phase6SyncMessage: null as string | null,
    visibilitySynced: true,
  };

  expect(phaseTransitionToast(msg, base))
    .toEqual({category: 'success', message: 'Moved to: Explore.'});
  expect(phaseTransitionToast(msg, {...base, phase6SyncMessage: 'Seeded 3 statements.'}))
    .toEqual({category: 'success', message: 'Seeded 3 statements. Moved to: Explore.'});
  expect(phaseTransitionToast(msg, {
    ...base, phase6SyncMessage: 'Two statements failed — check manually.',
  })).toEqual({
    category: 'warning',
    message: 'Two statements failed — check manually. Moved to: Explore.',
  });
  expect(phaseTransitionToast(msg, {
    ...base, visibilitySynced: false,
    phase6SyncMessage: 'Two statements failed — check manually.',
  })).toEqual({
    category: 'error',
    message: 'Phase moved, but updating results visibility in Polis failed. '
      + 'Two statements failed — check manually. Moved to: Explore.',
  });
});

test('Move on sends the phase the page shows, and a moved phase is said and re-read (#346)', async () => {
  const sent: unknown[] = [];
  let lifecycleReads = 0;
  server.use(
    http.put(PHASE_URL, async ({request}) => {
      sent.push(await request.json() as unknown);
      return HttpResponse.json({error: {
        code: 'transition_conflict',
        message: 'The conversation changed concurrently. Reload before retrying.',
      }}, {status: 409});
    }),
  );
  server.events.on('request:start', ({request}) => {
    if (request.method === 'GET' && new URL(request.url).pathname === '/api/v1/admin/conversations/7') lifecycleReads += 1;
  });
  renderLifecycle();

  await advance();

  expect(await screen.findByText(/has already moved to another phase/)).toBeVisible();
  expect(sent).toEqual([{confirmedPreconditionIds: expect.any(Array), sourcePhase: 'preparation'}]);
  // Read again, so the page shows where the consultation stands now.
  await waitFor(() => expect(lifecycleReads).toBeGreaterThan(1));
  server.events.removeAllListeners();
});
