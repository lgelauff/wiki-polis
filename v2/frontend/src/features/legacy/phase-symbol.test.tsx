import {Suspense} from 'react';
import {QueryClientProvider} from '@tanstack/react-query';
import {act, fireEvent, render, screen} from '@testing-library/react';
import {beforeEach, expect, test} from 'vitest';

import {PhaseMark, PhaseSymbol} from './phase-symbol';
import {MessageProvider} from '../../i18n/messages';
import {createQueryClient} from '../../query-client';
import {reportHtml} from './report-snapshot';
import {renderAsQqx} from '../../test/i18n';

beforeEach(() => renderAsQqx());

const NAME = '(phase-label-argument_mapping)';

function renderSymbol() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Suspense fallback={null}>
        <MessageProvider locale="qqx"><PhaseSymbol phase="argument_mapping" /><p>elsewhere</p></MessageProvider>
      </Suspense>
    </QueryClientProvider>,
  );
  return screen.findByRole('img', {name: NAME});
}

/** jsdom draws no ::after; the stylesheet shows the name while the symbol has focus and is
 *  not marked as put away. */
const nameShown = (symbol: HTMLElement) =>
  document.activeElement === symbol && !symbol.classList.contains('report-sym--tip-off');

test('a symbol standing alone is a focusable image named after its phase, not a control (#727)', async () => {
  const symbol = await renderSymbol();
  expect(symbol).toHaveAttribute('tabindex', '0');
  // The same name for the mouse (title) and for the label the stylesheet draws.
  expect(symbol).toHaveAttribute('title', NAME);
  expect(symbol).toHaveAttribute('data-name', NAME);
  expect(screen.queryByRole('button')).toBeNull();
});

test('focus shows the name on the side with room; Escape puts it away and keeps the focus', async () => {
  const symbol = await renderSymbol();
  symbol.getBoundingClientRect = () => DOMRect.fromRect({x: 10, y: 0, width: 24, height: 24});
  act(() => symbol.focus());
  expect(nameShown(symbol)).toBe(true);
  expect(symbol).toHaveClass('report-sym--tip-right');

  fireEvent.keyDown(symbol, {key: 'Escape'});
  expect(nameShown(symbol)).toBe(false);
  expect(symbol).toHaveFocus();
  // A click on it while it still has the focus shows the name again.
  fireEvent.pointerDown(symbol, {pointerType: 'mouse'});
  expect(nameShown(symbol)).toBe(true);

  // Coming back to it shows the name again.
  act(() => symbol.blur());
  symbol.getBoundingClientRect = () => DOMRect.fromRect({x: 600, y: 0, width: 24, height: 24});
  act(() => symbol.focus());
  expect(nameShown(symbol)).toBe(true);
  expect(symbol).toHaveClass('report-sym--tip-left');
});

test('a tap shows the name, a tap elsewhere puts it away, and a second tap brings it back', async () => {
  const symbol = await renderSymbol();
  fireEvent.pointerDown(symbol, {pointerType: 'touch'});
  expect(nameShown(symbol)).toBe(true);
  fireEvent.pointerDown(screen.getByText('elsewhere'), {pointerType: 'touch'});
  expect(nameShown(symbol)).toBe(false);
  fireEvent.pointerDown(symbol, {pointerType: 'touch'});
  expect(nameShown(symbol)).toBe(true);
});

test('beside a name the symbol is decoration, and a phase without a symbol gets none', () => {
  const {container, rerender} = render(<PhaseMark phase="submission" />);
  expect(container.firstElementChild).toHaveAttribute('aria-hidden', 'true');
  expect(container.querySelector('[tabindex], [title], [aria-label]')).toBeNull();
  rerender(<PhaseMark phase="featured_selection" />);
  expect(container).toBeEmptyDOMElement();
});

test('a name put away on this screen still shows in the saved report', async () => {
  const symbol = await renderSymbol();
  act(() => symbol.focus());
  fireEvent.keyDown(symbol, {key: 'Escape'});
  const saved = new DOMParser().parseFromString(reportHtml(document.body, {title: '', note: ''}), 'text/html');
  expect(saved.querySelector('.report-sym')!.className).toBe('report-sym');
});
