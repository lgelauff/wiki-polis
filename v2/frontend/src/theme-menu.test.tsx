import {act, fireEvent, render, screen} from '@testing-library/react';
import {beforeAll, beforeEach, expect, it, vi} from 'vitest';

import {ThemeMenu} from './theme-menu';

vi.mock('./i18n/messages', () => ({useMessage: () => (key: string) => key}));

const root = document.documentElement;
let deviceDark = false;
let deviceChanged = () => {};

beforeAll(async () => {
  vi.stubGlobal('matchMedia', () => ({
    get matches() { return deviceDark; },
    addEventListener: (_name: string, listener: () => void) => { deviceChanged = listener; },
  }));
  // Once only, as on a page: the script adds window listeners.
  // @ts-expect-error The page loads this as a plain script, so it has no types.
  await import('../../static/theme.js');
});

function choose(value: string) {
  fireEvent.change(screen.getByRole('combobox', {name: 'base-theme-label'}), {target: {value}});
}

beforeEach(() => {
  localStorage.clear();
  deviceDark = false;
  window.dispatchEvent(new CustomEvent('proto-theme', {detail: 'auto'}));
});

it('follows the device until the reader chooses, and again afterwards', () => {
  render(<ThemeMenu className="lang-select" />);
  expect(root.dataset.theme).toBe('light');
  deviceDark = true;
  deviceChanged();
  expect(root.dataset.theme).toBe('dark');

  choose('light');
  expect(root.dataset.theme).toBe('light');
  expect(localStorage.getItem('theme')).toBe('light');
  deviceChanged();
  expect(root.dataset.theme).toBe('light');

  choose('auto');
  expect(root.dataset.theme).toBe('dark');
});

it('follows a choice made in another tab', () => {
  render(<ThemeMenu className="lang-select" />);
  act(() => { window.dispatchEvent(new StorageEvent('storage', {key: 'theme', newValue: 'dark'})); });
  expect(root.dataset.theme).toBe('dark');
  expect(screen.getByRole('combobox')).toHaveValue('dark');
});

it('still switches when the browser refuses storage', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('refused'); });
  render(<ThemeMenu className="lang-select" />);
  choose('dark');
  expect(root.dataset.theme).toBe('dark');
  expect(screen.getByRole('combobox')).toHaveValue('dark');
});
