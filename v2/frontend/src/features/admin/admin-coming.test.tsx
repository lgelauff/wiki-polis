import {expect, test} from 'vitest';

// The source of every console file, read as text: these checks are about how the
// "Also coming" lines are built, not about what they say.
const sources = import.meta.glob<string>('./*.tsx', {eager: true, query: '?raw', import: 'default'});
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.tsx'));

test('every "Also coming" line is written through AdminComing', () => {
  const written = production
    .filter(([path, source]) => path !== './admin-coming.tsx' && source.includes('Also coming:'))
    .map(([path]) => path);
  expect(written).toEqual([]);
});

test('every AdminComing line carries an issue number, and none points at the closed epic #473', () => {
  let lines = 0;
  for (const [path, source] of production) {
    if (path === './admin-coming.tsx') continue;
    // In JSX: <AdminComing what="…" issue={N} />.
    for (const use of source.match(/<AdminComing\b[^>]*>/g) ?? []) {
      if (use.includes('{...')) continue;            // spread from a list, checked below
      lines += 1;
      expect(use, path).toMatch(/\bissue=\{\d+\}/);
      expect(use, path).not.toMatch(/\bissue=\{473\}/);
    }
    // In a list that is spread into AdminComing: {what: '…', issue: N}.
    for (const entry of source.match(/\{what: [^}]*\}/g) ?? []) {
      lines += 1;
      expect(entry, path).toMatch(/\bissue: \d+\b/);
      expect(entry, path).not.toMatch(/\bissue: 473\b/);
    }
  }
  expect(lines).toBeGreaterThan(0);
});
