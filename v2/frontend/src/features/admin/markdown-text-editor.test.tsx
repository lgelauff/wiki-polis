import {Suspense, useState} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {fireEvent, render, screen} from '@testing-library/react';
import {expect, test, vi} from 'vitest';

import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {MarkdownTextEditor} from './markdown-text-editor';

// jsdom has no layout; ProseMirror asks for rectangles when it scrolls the cursor into view.
const noRects = () => Object.assign([], {item: () => null}) as unknown as DOMRectList;
const noRect = () => new DOMRect();
Object.assign(Range.prototype, {getClientRects: noRects, getBoundingClientRect: noRect});

function Harness({initial, onChange}: {initial: string; onChange: (markdown: string) => void}) {
  const [value, setValue] = useState(initial);
  return <>
    <MarkdownTextEditor label="Introduction" rows={4} value={value} onChange={(markdown) => { setValue(markdown); onChange(markdown); }} />
    <button type="button" onClick={() => setValue('Replaced from outside')}>Replace</button>
  </>;
}

async function renderEditor(initial: string) {
  const onChange = vi.fn();
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}><MessageProvider locale="en"><Harness initial={initial} onChange={onChange} /></MessageProvider></Suspense>
    </QueryClientProvider>,
  );
  await screen.findByRole('tab', {name: 'Markdown'});
  return onChange;
}

const openRich = () => fireEvent.click(screen.getByRole('tab', {name: 'Rich text'}));

test('the Markdown tab is open first, with the text in a labelled box', async () => {
  await renderEditor('Hello **there**');
  expect(screen.getByRole('tab', {name: 'Markdown'})).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('textbox', {name: 'Introduction'})).toHaveValue('Hello **there**');
});

test('the tabs move with the arrow keys', async () => {
  await renderEditor('Hello');
  const markdown = screen.getByRole('tab', {name: 'Markdown'});
  markdown.focus();
  fireEvent.keyDown(markdown, {key: 'ArrowRight'});
  const rich = screen.getByRole('tab', {name: 'Rich text'});
  expect(rich).toHaveAttribute('aria-selected', 'true');
  expect(rich).toHaveFocus();
  fireEvent.keyDown(rich, {key: 'Home'});
  expect(screen.getByRole('tab', {name: 'Markdown'})).toHaveFocus();
});

test('opening Rich text shows the text formatted and leaves the stored Markdown as typed', async () => {
  const onChange = await renderEditor('Hello **there**\n\n-  one');
  openRich();
  const box = screen.getByRole('textbox', {name: 'Introduction'});
  expect(box.querySelector('strong')?.textContent).toBe('there');
  expect(box.querySelector('ul li')?.textContent).toBe('one');
  // Turning bold on with nothing selected changes no text, so the Markdown is not rewritten.
  fireEvent.click(screen.getByRole('button', {name: 'Bold'}));
  expect(screen.getByRole('button', {name: 'Bold'})).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('tab', {name: 'Markdown'}));
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox', {name: 'Introduction'})).toHaveValue('Hello **there**\n\n-  one');
});

test('a list button turns the paragraph into a list item and back, and the Markdown follows', async () => {
  const onChange = await renderEditor('Hello');
  openRich();
  const bullets = screen.getByRole('button', {name: 'Bulleted list'});
  expect(bullets).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(bullets);
  expect(onChange).toHaveBeenLastCalledWith('- Hello');
  expect(bullets).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(bullets);
  expect(onChange).toHaveBeenLastCalledWith('Hello');
  fireEvent.click(screen.getByRole('button', {name: 'Numbered list'}));
  expect(onChange).toHaveBeenLastCalledWith('1. Hello');
});

test('a link with another scheme is refused with a message; an https link is added', async () => {
  const onChange = await renderEditor('');
  openRich();
  fireEvent.click(screen.getByRole('button', {name: 'Link'}));
  const address = screen.getByRole('textbox', {name: 'Link address'});
  fireEvent.change(address, {target: {value: 'javascript:alert(1)'}});
  fireEvent.click(screen.getByRole('button', {name: 'Insert link'}));
  expect(address).toHaveAttribute('aria-invalid', 'true');
  expect(address).toHaveAccessibleDescription('Use an address that starts with https://, http:// or mailto:.');
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.change(address, {target: {value: 'https://example.org'}});
  fireEvent.click(screen.getByRole('button', {name: 'Insert link'}));
  expect(onChange).toHaveBeenLastCalledWith('[https://example.org](https://example.org)');
  expect(screen.queryByRole('textbox', {name: 'Link address'})).toBeNull();
});

test('the toolbar is a labelled group of buttons that say whether they are on', async () => {
  await renderEditor('Hello');
  openRich();
  const toolbar = screen.getByRole('toolbar', {name: 'Formatting'});
  for (const name of ['Bold', 'Italic', 'Link', 'Bulleted list', 'Numbered list']) {
    expect(toolbar).toContainElement(screen.getByRole('button', {name}));
    expect(screen.getByRole('button', {name})).toHaveAttribute('aria-pressed');
  }
});

test('a text replaced from outside while Rich text is open is shown, and the next edit builds on it', async () => {
  const onChange = await renderEditor('Hello');
  openRich();
  fireEvent.click(screen.getByRole('button', {name: 'Replace'}));
  expect(screen.getByRole('textbox', {name: 'Introduction'})).toHaveTextContent('Replaced from outside');
  fireEvent.click(screen.getByRole('button', {name: 'Bulleted list'}));
  expect(onChange).toHaveBeenLastCalledWith('- Replaced from outside');
});

test('a note under the editor appears while the text holds HTML tags', async () => {
  await renderEditor('Plain text');
  // Catches typed HTML whose tags the page drops without a word in the editor.
  expect(document.querySelector('.md-editor-note')).toBeNull();
  fireEvent.change(screen.getByRole('textbox', {name: 'Introduction'}), {target: {value: 'Say <b>hello</b>'}});
  expect(document.querySelector('.md-editor-note')).not.toBeNull();
});
