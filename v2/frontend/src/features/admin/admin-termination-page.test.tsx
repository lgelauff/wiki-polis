import {QueryClientProvider} from '@tanstack/react-query';
import {render, screen} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect, test} from 'vitest';

import {App} from '../../app';
import {createQueryClient} from '../../query-client';
import {renderAsQqx, untranslatedCopy} from '../../test/i18n';

test('localises the deletion decision and confirmation while preserving the exact title', async () => {
  renderAsQqx();
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/app/admin/conversations/7/termination']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('heading', {name: '(admin-termination-title)'})).toBeVisible();
  expect(screen.getByRole('textbox')).toHaveAccessibleName(/Community strategy/);
  expect(untranslatedCopy([document.querySelector('.termination-shell')], [
    'Community strategy', 'community-strategy',
  ])).toEqual([]);
});
