import {expect, test} from 'vitest';

import {displayStatementNumber, statementIdFromNumber, statementNumber} from './statement-number';

/** People see a statement's Polis id plus one (owner Q58b); typed numbers map back. */
test('the first Polis statement is number 1, and a typed number maps back to its id', () => {
  expect(displayStatementNumber(0)).toBe('1');
  expect(statementNumber(14)).toBe(15);
  expect(statementIdFromNumber(statementNumber(14))).toBe(14);
});
