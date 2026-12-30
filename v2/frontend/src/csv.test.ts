import {expect, test} from 'vitest';

import {csv, withoutFormulaQuotes} from './csv';

/** What a spreadsheet shows for a one-column file: the cells without the CSV quoting. */
function cells(file: string) {
  return file.split('\r\n').filter(Boolean)
    .map((line) => (line.startsWith('"') ? line.slice(1, -1).replaceAll('""', '"') : line));
}

test('a statement exported to CSV and pasted back is the same text, and no cell is a formula', () => {
  const texts = ['-10% budget, for travel', '=SUM(A1)', '+1 for shorter meetings', '@home editing',
    '|a| matters', "'-10%' is too much", "' -10 \"quoted\"", "''=x", "'Free' knowledge", "Don't - ever", 'Plain'];
  const exported = cells(csv(texts.map((text) => [text])));

  expect(exported.filter((cell) => /^[=+\-@|]/.test(cell))).toEqual([]);
  expect(withoutFormulaQuotes(exported.join('\n')).split('\n')).toEqual(texts);
});
