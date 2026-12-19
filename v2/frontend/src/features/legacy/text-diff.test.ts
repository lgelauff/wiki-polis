import {expect, test} from 'vitest';
import {wordDiff} from './text-diff';

const side = (parts: ReturnType<typeof wordDiff>, kind: 'removed' | 'added') =>
  parts.filter((part) => part.kind !== kind).map((part) => part.text).join('');

test('a corrected word is one removal and one addition, the rest unchanged', () => {
  expect(wordDiff('We shoud meet less.', 'We should meet less.')).toEqual([
    {kind: 'same', text: 'We '},
    {kind: 'removed', text: 'shoud '},
    {kind: 'added', text: 'should '},
    {kind: 'same', text: 'meet less.'},
  ]);
});

test('the corrected text reads back whole, and the original word for word', () => {
  const before = 'Meetings  should be shorter , and fewer.';
  const after = 'Meetings should be shorter, and fewer!';
  const parts = wordDiff(before, after);
  expect(side(parts, 'removed')).toBe(after);
  // Unchanged words carry the corrected text's spacing.
  expect(side(parts, 'added').split(/\s+/)).toEqual(before.split(/\s+/));
});

test('identical texts have no change', () => {
  expect(wordDiff('Same text.', 'Same text.')).toEqual([{kind: 'same', text: 'Same text.'}]);
});
