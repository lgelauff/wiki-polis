import {saveFile} from './save-file';

/** A username or statement can begin with a spreadsheet formula. Neutralize before quoting. */
function cell(value: string | null) {
  if (value === null) return '';
  const text = /^\s*[=+@-]|^[\t\r\n]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function csv(rows: (string | null)[][]) {
  return rows.map((row) => row.map(cell).join(',')).join('\r\n') + '\r\n';
}

/** Hand the browser a file built from the visible rows without another request. */
export function downloadCsv(filename: string, text: string) {
  saveFile(new Blob([text], {type: 'text/csv;charset=utf-8'}), filename);
}
