import {expect, test} from 'vitest';
import {wordDiff} from './text-diff';

type Parts = ReturnType<typeof wordDiff>;
/** The text one side reads: the corrected one (unchanged and added parts) or the original. */
const corrected = (parts: Parts) => parts.filter((part) => part.kind === 'same' || part.kind === 'added').map((part) => part.text).join('');
const wordsIn = (text: string) => text.split(/\s+/).filter(Boolean).length;
const shown = (parts: Parts) => parts.map((part) => part.text).join('');

test('a corrected word is one removal and one addition, the rest unchanged', () => {
  expect(wordDiff('We shoud meet less.', 'We should meet less.')).toEqual([
    {kind: 'same', text: 'We '},
    {kind: 'removed', text: 'shoud'},
    {kind: 'gap', text: ' '},
    {kind: 'added', text: 'should'},
    {kind: 'same', text: ' meet less.'},
  ]);
});

test('the corrected text reads back whole, and the original word for word', () => {
  const before = 'Meetings  should be shorter , and fewer.';
  const after = 'Meetings should be shorter, and fewer!';
  const parts = wordDiff(before, after);
  expect(corrected(parts)).toBe(after);
  const original = parts.filter((part) => part.kind === 'same' || part.kind === 'removed').map((part) => part.text).join('');
  expect(original.split(/\s+/)).toEqual(before.split(/\s+/));
});

test('a changed last word stays apart from its replacement', () => {
  const parts = wordDiff('Share infrastructure funding', 'Share infrastructure funding.');
  expect(shown(parts)).toBe('Share infrastructure funding funding.');
  expect(corrected(parts)).toBe('Share infrastructure funding.');
});

test('no removed or added part starts or ends with a space', () => {
  for (const [before, after] of [
    ['We shoud meet less often', 'We should meet less'],
    ['Teh meetings are long', 'The long meetings are long and dull'],
    ['a b c', 'x y z'],
  ] as const) {
    const parts = wordDiff(before, after);
    for (const part of parts.filter((item) => item.kind === 'removed' || item.kind === 'added')) {
      expect(part.text).toBe(part.text.trim());
    }
    expect(corrected(parts)).toBe(after);
    // Every word is apart from the next on screen.
    // No word is glued to the next on screen: the page shows as many words as the parts hold.
    expect(wordsIn(shown(parts))).toBe(parts.reduce((count, part) => count + wordsIn(part.text), 0));
  }
});

test('identical texts have no change', () => {
  expect(wordDiff('Same text.', 'Same text.')).toEqual([{kind: 'same', text: 'Same text.'}]);
});

test('a difference in spacing alone has no change', () => {
  expect(wordDiff('Same  text. ', 'Same text.').every((part) => part.kind === 'same')).toBe(true);
});
