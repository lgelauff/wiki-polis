/** The rows a "Based on" sort orders: a statement, and the statement it was derived from. */
type Lineage = {id: number; provenance: {derivedFromId: number} | null};

/** One row of a "Based on" list. `depth` is how many rewordings away from the family's
 *  original the row is (0 for the original). `context` is set on the first row of a family
 *  whose original is not on screen: that original, shown above the family as a line to read,
 *  not as a row to moderate. */
export type BasedOnEntry<Row> = {row: Row; depth: number; context: Row | null};

/** Every row as it is, for the sorts that do not group: no depth, no context. */
export function flatEntries<Row>(rows: readonly Row[]): BasedOnEntry<Row>[] {
  return rows.map((row) => ({row, depth: 0, context: null}));
}

/**
 * "Based on" sorts by family (#707). A family is an original statement with all its
 * rewordings, rewordings of rewordings included, across every list (approved, unmoderated,
 * hidden): `all` holds them all, `rows` only what is on screen. The Moderation queue and the
 * Content statement list both sort with this one function, so the option means the same on
 * both pages; it sorts what is already loaded and refetches nothing.
 *
 * - The biggest family comes first. Size counts the family in every list, not only the
 *   rows on screen (overnight default, 2026-12-17; reversible). Families of equal size keep
 *   the order their originals arrived in (lowest number first). A statement nobody
 *   reworded is a family of one, so those come last, oldest first.
 * - Within a family: the original, then each rewording directly under the statement it
 *   rewords, older rewordings first.
 * - When the original is not on screen, the family's first row carries it as `context`.
 *
 * A statement derived from one that is in no list (removed in Polis, say) is an original
 * of its own. Statements that derive from each other in a circle have no original; the
 * lowest number in the circle stands in for it, as on the server (`_family_roots`), so the
 * whole circle stays together and on the list.
 */
export function sortByFamily<Row extends Lineage>(
  rows: readonly Row[], all: readonly Row[],
): BasedOnEntry<Row>[] {
  const byId = new Map<number, Row>();
  for (const row of [...all, ...rows]) byId.set(row.id, row);
  const parentOf = (id: number): number | null => {
    const source = byId.get(id)?.provenance?.derivedFromId;
    return source !== undefined && source !== id && byId.has(source) ? source : null;
  };

  const roots = new Map<number, number>();
  const rootOf = (start: number): number => {
    const path: number[] = [];
    const seen = new Set<number>();
    let current = start;
    let root: number;
    for (;;) {
      const known = roots.get(current);
      if (known !== undefined) { root = known; break; }
      if (seen.has(current)) {
        // A circle: its lowest number is the original.
        root = Math.min(...path.slice(path.indexOf(current)));
        break;
      }
      seen.add(current);
      path.push(current);
      const parent = parentOf(current);
      if (parent === null) { root = current; break; }
      current = parent;
    }
    for (const id of path) roots.set(id, root);
    return root;
  };

  const ids = [...byId.keys()].sort((left, right) => left - right);
  const children = new Map<number, number[]>();
  const size = new Map<number, number>();
  for (const id of ids) {
    const root = rootOf(id);
    size.set(root, (size.get(root) ?? 0) + 1);
    const parent = parentOf(id);
    // The original of a circle is placed first, so the link into it is not followed.
    if (parent !== null && id !== root) children.set(parent, [...(children.get(parent) ?? []), id]);
  }

  const shown = new Set(rows.map((row) => row.id));
  const families = [...new Set(rows.map((row) => rootOf(row.id)))]
    .sort((left, right) => (size.get(right) ?? 0) - (size.get(left) ?? 0) || left - right);

  const out: BasedOnEntry<Row>[] = [];
  for (const root of families) {
    let context: Row | null = shown.has(root) ? null : byId.get(root) ?? null;
    const placed = new Set<number>();
    const place = (id: number, depth: number) => {
      if (placed.has(id)) return;
      placed.add(id);
      if (shown.has(id)) {
        out.push({row: byId.get(id)!, depth, context});
        context = null;
      }
      for (const child of children.get(id) ?? []) place(child, depth + 1);
    };
    place(root, 0);
  }
  return out;
}
