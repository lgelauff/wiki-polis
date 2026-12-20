/** A word-level difference between two short texts (#600: a corrected featured statement
 *  in the report, shown inline, struck and underlined, owner Q155). A removed or added
 *  part holds words only, never a space at its edge, so the strike or underline stops at
 *  the word. Joining the unchanged and added parts gives the corrected text; a `gap` is a
 *  space shown only to keep a removed word apart from its neighbour, as in
 *  "funding funding." for "funding" corrected to "funding.". */
export type DiffPart = {kind: 'same' | 'removed' | 'added' | 'gap'; text: string};

type Word = {word: string; space: string};

function words(text: string): Word[] {
  return [...text.trim().matchAll(/(\S+)(\s*)/g)].map((match) => ({word: match[1]!, space: match[2]!}));
}

export function wordDiff(before: string, after: string): DiffPart[] {
  const a = words(before);
  const b = words(after);
  // Longest common subsequence of words; statements are at most 280 characters.
  const lcs: number[][] = Array.from({length: a.length + 1}, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      lcs[i]![j] = a[i]!.word === b[j]!.word
        ? lcs[i + 1]![j + 1]! + 1
        : Math.max(lcs[i + 1]![j]!, lcs[i]![j + 1]!);
    }
  }
  // Each word, then the corrected text's space after it; a removed word has none.
  const pieces: {kind: DiffPart['kind']; text: string; space?: boolean}[] = [];
  const emit = (kind: 'same' | 'removed' | 'added', word: Word) => {
    const last = pieces.at(-1);
    if (last && !last.space) pieces.push({kind: 'gap', text: ' ', space: true});
    pieces.push({kind, text: word.word});
    if (kind !== 'removed' && word.space) pieces.push({kind: 'same', text: word.space, space: true});
  };
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i]!.word === b[j]!.word) {
      emit('same', b[j]!);
      i += 1;
      j += 1;
    } else if (j >= b.length || (i < a.length && lcs[i + 1]![j]! >= lcs[i]![j + 1]!)) {
      emit('removed', a[i]!);
      i += 1;
    } else {
      emit('added', b[j]!);
      j += 1;
    }
  }
  // A space between two removed (or two added) words belongs inside that part.
  const parts: DiffPart[] = [];
  pieces.forEach((piece, index) => {
    const [prev, next] = [pieces[index - 1], pieces[index + 1]];
    const kind = piece.space && prev && next && prev.kind === next.kind && prev.kind !== 'same'
      ? (piece.kind === 'gap' || prev.kind === 'added' ? prev.kind : piece.kind)
      : piece.kind;
    const last = parts.at(-1);
    if (last && last.kind === kind) last.text += piece.text;
    else parts.push({kind, text: piece.text});
  });
  return parts;
}
