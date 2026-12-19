import {expect, test} from 'vitest';

import {sortByFamily} from './admin-based-on';

type Row = {id: number; provenance: {derivedFromId: number} | null};

const row = (id: number, derivedFromId?: number): Row => (
  {id, provenance: derivedFromId === undefined ? null : {derivedFromId}}
);

/** The sorted list as "id@depth", with "(context id)" where an original is shown above it. */
function layout(rows: Row[], all: Row[] = rows) {
  return sortByFamily(rows, all).map(({row: item, depth, context}) => (
    `${context ? `(${context.id}) ` : ''}${item.id}@${depth}`
  ));
}

test('the plain case: statements nobody reworded keep the order they arrived in', () => {
  expect(layout([row(3), row(1), row(2)])).toEqual(['1@0', '2@0', '3@0']);
});

test('the biggest family comes first, a family of one last', () => {
  expect(layout([row(1), row(2), row(3, 2), row(4, 2), row(5, 1)]))
    .toEqual(['2@0', '3@1', '4@1', '1@0', '5@1']);
});

test('families of equal size keep the order their originals arrived in', () => {
  expect(layout([row(7), row(8, 7), row(2), row(9, 2)]))
    .toEqual(['2@0', '9@1', '7@0', '8@1']);
});

test('a chain: each rewording sits directly under the statement it rewords', () => {
  expect(layout([row(1), row(2, 1), row(3, 1), row(4, 2), row(5, 4)]))
    .toEqual(['1@0', '2@1', '4@2', '5@3', '3@1']);
});

test('an original in another list is shown as context above its family', () => {
  const approved = [row(1), row(4)];
  const pending = [row(5, 1), row(6, 5), row(7)];
  expect(layout(pending, [...approved, ...pending])).toEqual(['(1) 5@1', '6@2', '7@0']);
});

test('family size counts every list, not only the rows on screen', () => {
  // On screen: 10 with one rewording, and 11 alone; but 11's family has three more
  // rewordings in the other lists, so it is the bigger family.
  const pending = [row(10), row(12, 10), row(11)];
  const elsewhere = [row(13, 11), row(14, 11), row(15, 13)];
  expect(layout(pending, [...pending, ...elsewhere])).toEqual(['11@0', '10@0', '12@1']);
});

test('a rewording whose source is in no list is an original of its own', () => {
  expect(layout([row(2, 99), row(1)])).toEqual(['1@0', '2@0']);
});

test('statements that derive from each other in a circle stay together and on the list', () => {
  expect(layout([row(4, 3), row(3, 5), row(5, 4), row(1)]))
    .toEqual(['3@0', '4@1', '5@2', '1@0']);
});
