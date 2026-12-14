import {Suspense, useState} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {NUDGE_AFTER_MS, WritingTips} from './writing-tips';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';

/** Writing tips in the statement box (#462, owner B9-1): open the first time, folded
 *  after; one quiet "Need some tips?" after a 30-second pause while folded. */

beforeEach(() => {
  globalThis.localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** The tips beside a text box that has the focus, as in the composer. */
function Box() {
  const [text, setText] = useState('');
  return <>
    <WritingTips text={text} />
    <textarea aria-label="statement" value={text} onChange={(event) => setText(event.target.value)} autoFocus />
  </>;
}

async function renderBox() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale="qqx"><Box /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  return screen.findByRole('textbox', {name: 'statement'}, {timeout: 10_000});
}

const toggle = () => screen.getAllByRole('button', {name: /\(conv-tips-(show|hide)\)/})[0]!;

test('the first time, the tips are open and the text box keeps the focus', async () => {
  const box = await renderBox();

  expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  expect(document.getElementById(toggle().getAttribute('aria-controls')!)).not.toBeNull();
  expect(screen.getByText('(conv-tips-one-claim)')).toBeVisible();
  expect(box).toHaveFocus();
});

test('the next time they are folded, and the button unfolds them', async () => {
  globalThis.localStorage.setItem('proto-writing-tips-seen', '1');
  await renderBox();

  expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByText('(conv-tips-one-claim)')).not.toBeVisible();
  fireEvent.click(toggle());
  expect(screen.getByText('(conv-tips-one-claim)')).toBeVisible();
});

test('writing with them open is remembered for next time; only opening the box is not', async () => {
  const box = await renderBox();
  expect(globalThis.localStorage.getItem('proto-writing-tips-seen')).toBeNull();

  fireEvent.change(box, {target: {value: 'M'}});
  expect(globalThis.localStorage.getItem('proto-writing-tips-seen')).toBe('1');
});

test('storage that cannot be read shows the tips, and nothing breaks', async () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
  await renderBox();

  expect(screen.getByText('(conv-tips-one-claim)')).toBeVisible();
});

test('a pause while folded brings one quiet offer, announced and never focused', async () => {
  globalThis.localStorage.setItem('proto-writing-tips-seen', '1');
  vi.useFakeTimers({shouldAdvanceTime: true});
  const box = await renderBox();

  fireEvent.change(box, {target: {value: 'Meetings'}});
  act(() => { vi.advanceTimersByTime(NUDGE_AFTER_MS - 1000); });
  // Typing again restarts the pause.
  fireEvent.change(box, {target: {value: 'Meetings should'}});
  act(() => { vi.advanceTimersByTime(NUDGE_AFTER_MS - 1000); });
  expect(screen.queryByText(/conv-tips-nudge\)/)).toBeNull();
  act(() => { vi.advanceTimersByTime(2000); });

  const nudge = screen.getByText(/\(conv-tips-nudge\)/);
  // Only the sentence is announced, not the buttons after it.
  expect(nudge.closest('[aria-live="polite"]')).toHaveTextContent(/^\(conv-tips-nudge\)$/);
  expect(box).toHaveFocus();
});

test('a dismissed offer does not come back', async () => {
  globalThis.localStorage.setItem('proto-writing-tips-seen', '1');
  vi.useFakeTimers({shouldAdvanceTime: true});
  const box = await renderBox();

  act(() => { vi.advanceTimersByTime(NUDGE_AFTER_MS + 10); });
  fireEvent.click(screen.getByRole('button', {name: '(conv-tips-nudge-dismiss)'}));
  fireEvent.change(box, {target: {value: 'More text'}});
  act(() => { vi.advanceTimersByTime(3 * NUDGE_AFTER_MS); });

  expect(screen.queryByText(/\(conv-tips-nudge\)/)).toBeNull();
});

test('no offer while the tips are open', async () => {
  vi.useFakeTimers({shouldAdvanceTime: true});
  await renderBox();

  act(() => { vi.advanceTimersByTime(3 * NUDGE_AFTER_MS); });

  expect(screen.queryByText(/\(conv-tips-nudge\)/)).toBeNull();
});
