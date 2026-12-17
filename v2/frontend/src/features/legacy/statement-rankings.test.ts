import {expect, test} from 'vitest';

import type {components} from '../../api/schema';
import {percentMidpoint, rankOpinionStatements, voteBarWidths} from './statement-rankings';

type Statement = components['schemas']['ResultsStatement'];

// The tally as the server sends it: withheld below the reporting floor of 10 responses.
function row(id: number, agree: number, pass: number, disagree: number): Statement {
  const voters = agree + pass + disagree;
  const share = (n: number) => Math.round((100 * n) / voters);
  const tally = voters < 10
    ? {counts: null, percentages: null, belowFloor: true}
    : {
      counts: {agree, pass, disagree, voters},
      percentages: {agree: share(agree), pass: share(pass), disagree: share(disagree)},
      belowFloor: false,
    };
  // As the server lists it (#699): at least two thirds of the responses agree.
  const mark = voters >= 10 && 3 * agree >= 2 * voters ? {significant: false} : null;
  return {
    featuredStatementId: id, statement: `Statement ${id}`, initial: tally, informed: tally,
    agreementShift: null, consensus: {initial: mark, informed: mark}, viewerChoice: null, viewerGroupChoice: null, viewerMatchesGroup: null,
    personalDelta: null,
  };
}

const ids = (statements: Statement[]) => statements.map((s) => s.featuredStatementId);

test('a tally the server withheld is never ranked', () => {
  const {consensus, divisive} = rankOpinionStatements(
    [row(1, 9, 0, 0), row(2, 4, 0, 5), row(3, 7, 0, 3)],
    'informed',
  );

  expect(ids(consensus)).toEqual([3]);
  expect(ids(divisive)).toEqual([3]);
});

test('an all-pass statement is not the most divisive', () => {
  const {divisive} = rankOpinionStatements([row(1, 0, 20, 0), row(2, 12, 0, 8)], 'informed');

  expect(ids(divisive)).toEqual([2]);
});

test('a one-sided statement is not divisive', () => {
  const {divisive} = rankOpinionStatements([row(1, 20, 0, 0), row(2, 0, 2, 18)], 'informed');

  expect(divisive).toEqual([]);
});

test('divisive ranks by the smaller side, at most three', () => {
  const {divisive} = rankOpinionStatements(
    [row(1, 18, 0, 2), row(2, 10, 0, 10), row(3, 6, 10, 4), row(4, 14, 0, 6), row(5, 12, 0, 8)],
    'informed',
  );

  expect(ids(divisive)).toEqual([2, 5, 4]);
});

// Before the final report the server sends bands (reporting_rules.percent_band).
function bandedRow(id: number, agree: number, pass: number, disagree: number, listed = false): Statement {
  const band = (percent: number) => {
    const lower = Math.min(Math.floor(percent / 10) * 10, 90);
    return {lower, upper: lower + 10};
  };
  const tally = {
    counts: null, percentages: {agree: band(agree), pass: band(pass), disagree: band(disagree)}, belowFloor: false,
  };
  return {
    ...row(id, 0, 0, 0), initial: null, informed: tally,
    consensus: {initial: null, informed: listed ? {significant: false} : null},
  };
}

test('banded statements rank by band; the same band keeps the order the server sent', () => {
  const {consensus} = rankOpinionStatements(
    [bandedRow(1, 67, 3, 30, true), bandedRow(2, 91, 4, 5, true), bandedRow(3, 68, 2, 30, true),
      bandedRow(4, 75, 5, 20, true), bandedRow(5, 62, 8, 30)],
    'informed',
  );

  expect(ids(consensus)).toEqual([2, 4, 1, 3]);
});

test('the consensus list is what the server listed: every such statement, nothing else (#699)', () => {
  // 7 of 10 agree is listed; 6 of 10 is not, however high it ranks; no cap of three.
  const {consensus} = rankOpinionStatements(
    [row(1, 6, 0, 4), row(2, 7, 0, 3), row(3, 20, 0, 0), row(4, 9, 1, 0), row(5, 8, 2, 0)],
    'informed',
  );

  expect(ids(consensus)).toEqual([3, 4, 5, 2]);
});

test('no statement qualifies: the consensus list is empty', () => {
  const {consensus} = rankOpinionStatements([row(1, 6, 0, 4), row(2, 5, 5, 0)], 'informed');

  expect(consensus).toEqual([]);
});

test('a banded statement with either side in the lowest band is not divisive', () => {
  const {divisive} = rankOpinionStatements(
    [bandedRow(1, 91, 4, 5), bandedRow(2, 45, 10, 45), bandedRow(3, 9, 1, 90), bandedRow(4, 70, 10, 20)],
    'informed',
  );

  expect(ids(divisive)).toEqual([2, 4]);
});

test('a band is drawn at its middle, a whole percent where it is', () => {
  expect(percentMidpoint({lower: 10, upper: 20})).toBe(15);
  expect(percentMidpoint({lower: 90, upper: 100})).toBe(95);
  expect(percentMidpoint(53)).toBe(53);
});

test('a banded bar is scaled to fill its width; a whole-percent bar is left as it is', () => {
  const band = (lower: number) => ({lower, upper: lower + 10});
  const banded = voteBarWidths({agree: band(30), disagree: band(30), pass: band(30)});
  expect(banded.agree + banded.disagree + banded.pass).toBeCloseTo(100, 6);
  expect(banded.agree).toBeCloseTo(banded.pass, 6);
  // 33 + 33 + 33: the final report's bar keeps its rounded shares.
  expect(voteBarWidths({agree: 33, disagree: 33, pass: 33})).toEqual({agree: 33, disagree: 33, pass: 33});
});

test('the lowest band is drawn empty, not as a sliver', () => {
  const band = (lower: number) => ({lower, upper: lower + 10});
  const widths = voteBarWidths({agree: band(90), disagree: band(0), pass: band(0)});
  expect(widths).toEqual({agree: 100, disagree: 0, pass: 0});
});
