import {Suspense, useState} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, expect, test, vi} from 'vitest';

import {NUDGE_AFTER_MS, WritingTipsButton, WritingTipsNudge, useWritingTips} from './writing-tips';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';

/** Writing tips as a small pop-up (#711, replacing #462's inline list): "Writing tips"
 *  opens it; Esc, a click outside or its close button close it and the focus goes back;
 *  the quiet pause line (owner B9-1) opens the same pop-up. */

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** The tips around a text box that has the focus, as in the composer. */
function Box() {
  const [text, setText] = useState('');
  const tips = useWritingTips();
  return <>
    <p>helper <WritingTipsButton tips={tips} /></p>
    <WritingTipsNudge text={text} tips={tips} />
    <textarea aria-label="statement" value={text} onChange={(event) => setText(event.target.value)} autoFocus />
    <p>elsewhere</p>
  </>;
}

async function renderBox(locale = 'qqx') {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale={locale}><Box /></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  return screen.findByRole('textbox', {name: 'statement'}, {timeout: 10_000});
}

const opener = () => screen.getByRole('button', {name: '(conv-writing-tips)', expanded: false});

test('nothing about the tips is on the page until asked for: no list, no hide control', async () => {
  await renderBox();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('list')).toBeNull();
  expect(opener()).toHaveAttribute('aria-expanded', 'false');
});

test('"Writing tips" opens a non-modal pop-up with the four tips, and Esc closes it', async () => {
  const box = await renderBox();
  fireEvent.click(opener());

  const dialog = screen.getByRole('dialog', {name: '(conv-writing-tips)'});
  expect(dialog).not.toHaveAttribute('aria-modal', 'true');
  expect(dialog.querySelectorAll('li')).toHaveLength(4);
  expect(dialog).toHaveFocus();
  const link = screen.getByRole('link', {name: /conv-tip-guide/});
  expect(link).toHaveAttribute('href', '/help/statements');
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener');
  // The text box is still there and usable beside it.
  expect(box).not.toHaveAttribute('aria-hidden');
  expect(screen.getByRole('button', {name: '(conv-writing-tips)', expanded: true})).toBeInTheDocument();

  fireEvent.keyDown(dialog, {key: 'Escape'});
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener()).toHaveFocus();
});

test('the close button and a click outside close it, focus back on "Writing tips"', async () => {
  await renderBox();
  fireEvent.click(opener());
  fireEvent.click(screen.getByRole('button', {name: '(base-dismiss)'}));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener()).toHaveFocus();

  fireEvent.click(opener());
  // A click inside does not close it.
  fireEvent.pointerDown(screen.getByRole('dialog'));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  fireEvent.pointerDown(screen.getByText('elsewhere'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener()).toHaveFocus();
});

test('Esc still closes it after Tab has taken the focus out of it', async () => {
  const box = await renderBox();
  fireEvent.click(opener());
  // Focus has moved on past "Close", to the text box.
  box.focus();
  fireEvent.keyDown(box, {key: 'Escape'});
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener()).toHaveFocus();
});

test('a pause in writing offers the tips once; that offer opens the same pop-up', async () => {
  // The messages load on real timers (findBy polls with setTimeout); the pause timer
  // starts with the first change, after the switch to fake ones.
  const box = await renderBox();
  vi.useFakeTimers();
  fireEvent.change(box, {target: {value: 'A draft'}});
  expect(screen.queryByText('(conv-tips-nudge)')).toBeNull();

  act(() => { vi.advanceTimersByTime(NUDGE_AFTER_MS); });
  expect(screen.getByText('(conv-tips-nudge)')).toBeInTheDocument();
  // The nudge's own "Writing tips" is the second one on the page.
  const nudgeButton = screen.getAllByRole('button', {name: '(conv-writing-tips)'})[1]!;
  fireEvent.click(nudgeButton);
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(screen.queryByText('(conv-tips-nudge)')).toBeNull();

  // The nudge's button is gone, so the focus goes to the other "Writing tips".
  fireEvent.keyDown(screen.getByRole('dialog'), {key: 'Escape'});
  expect(opener()).toHaveFocus();

  // Once only.
  fireEvent.change(box, {target: {value: 'A longer draft'}});
  act(() => { vi.advanceTimersByTime(2 * NUDGE_AFTER_MS); });
  expect(screen.queryByText('(conv-tips-nudge)')).toBeNull();
});

test('"No, thanks" puts the offer away for good', async () => {
  // The messages load on real timers (findBy polls with setTimeout); the pause timer
  // starts with the first change, after the switch to fake ones.
  const box = await renderBox();
  vi.useFakeTimers();
  fireEvent.change(box, {target: {value: 'A draft'}});
  act(() => { vi.advanceTimersByTime(NUDGE_AFTER_MS); });
  fireEvent.click(screen.getByRole('button', {name: '(conv-tips-nudge-dismiss)'}));
  expect(screen.queryByText('(conv-tips-nudge)')).toBeNull();
  act(() => { vi.advanceTimersByTime(2 * NUDGE_AFTER_MS); });
  expect(screen.queryByText('(conv-tips-nudge)')).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
});
