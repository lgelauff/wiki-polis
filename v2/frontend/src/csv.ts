import {saveFile} from './save-file';

/** A username or statement can begin with a spreadsheet formula. Neutralize before quoting.
 *  A quote already in front counts too, so that `withoutFormulaQuotes` can undo every cell. */
function cell(value: string | null) {
  if (value === null) return '';
  const text = /^[\s']*[=+@|-]|^[\t\r\n]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/** Statements copied from one of these files, one per line, as they were before `cell`. */
export function withoutFormulaQuotes(text: string) {
  return text.replace(/^'(?=[^\S\r\n]*(?:'[^\S\r\n]*)*[=+@|-])/gm, '');
}

export function csv(rows: (string | null)[][]) {
  return rows.map((row) => row.map(cell).join(',')).join('\r\n') + '\r\n';
}

/** Hand the browser a file built from the visible rows without another request. */
export function downloadCsv(filename: string, text: string) {
  saveFile(new Blob([text], {type: 'text/csv;charset=utf-8'}), filename);
}
