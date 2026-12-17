import {waitFor} from '@testing-library/react';
import {afterEach, expect, test, vi} from 'vitest';

import {consumeLinkedCode} from './access-code-link';

// main.tsx itself, imported for real with a root element in the document. The app is
// replaced by a probe: what matters here is what main.tsx has done to the address by the
// time the app first renders, which is before any request of the app (the session, the
// messages) can be sent. A structural check on the order of lines in main.tsx would not
// notice a call that is there but does nothing.

const seen = vi.hoisted(() => ({addresses: [] as string[], requests: [] as string[]}));
vi.mock('./app', () => ({
  App: () => {
    seen.addresses.push(globalThis.location.href);
    return null;
  },
}));

const CODE = 'K7Q2M9X4TBCD';  // synthetic
const PAGE = '/c/library-hours/v';

afterEach(() => {
  document.getElementById('root')?.remove();
  consumeLinkedCode(PAGE);
});

test('start-up takes a linked code out of the address before the app renders or fetches', async () => {
  globalThis.history.replaceState(null, '', `${PAGE}?v=${CODE}&uselang=en#top`);
  const root = document.createElement('div');
  root.id = 'root';
  document.body.append(root);
  const fetched = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
    seen.requests.push(`${String(input instanceof Request ? input.url : input)} from ${globalThis.location.href}`);
    return Promise.reject(new Error('no network in this test'));
  });

  await import('./main');
  await waitFor(() => expect(seen.addresses.length).toBeGreaterThan(0));

  const clean = new URL(`${PAGE}?uselang=en#top`, globalThis.location.origin).toString();
  // Every render of the app saw the address without the code.
  expect(new Set(seen.addresses)).toEqual(new Set([clean]));
  // Nothing was requested while the code was still in the address.
  expect(seen.requests.filter((line) => line.includes(CODE))).toEqual([]);
  expect(globalThis.location.href).toBe(clean);
  // The code is held for the code page, in memory.
  expect(consumeLinkedCode(PAGE)).toBe(CODE);
  fetched.mockRestore();
});
