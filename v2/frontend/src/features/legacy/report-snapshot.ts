/** The published report as one self-contained HTML file (#759).
 *
 *  The report the page shows is the copy the server stored at publication, so the file is
 *  that copy as this reader sees it, in their language. It is made from the page itself:
 *  the rendered report, every "more" opened, links made absolute, the page's styles
 *  and phase symbols inlined, no script. The report is not sent to the server. */

import {escapeHtml} from '../../i18n/rich-html';

/** Marks what the page shows around the report and the file leaves out: the actions row,
 *  the back link. */
export const SNAPSHOT_OMIT = 'data-snapshot-omit';

function pageStyles(doc: Document): string {
  const rules: string[] = [];
  for (const sheet of Array.from(doc.styleSheets)) {
    try {
      for (const rule of Array.from(sheet.cssRules)) rules.push(rule.cssText);
    } catch {
      // A stylesheet from another origin cannot be read; the file goes without it.
    }
  }
  // The styles go inside one <style> element: no rule may close it.
  return rules.join('\n').replace(/<\/style/gi, '<\\/style');
}

export function reportHtml(root: HTMLElement, {title, note}: {title: string; note: string}): string {
  const doc = root.ownerDocument;
  const clone = root.cloneNode(true) as HTMLElement;
  clone.querySelectorAll(`[${SNAPSHOT_OMIT}]`).forEach((node) => node.remove());
  clone.querySelectorAll('details').forEach((node) => node.setAttribute('open', ''));
  clone.querySelectorAll('a[href]').forEach((node) => {
    node.setAttribute('href', new URL(node.getAttribute('href')!, doc.location.href).href);
  });
  // Where a phase symbol's name was shown, or that it was put away, is this screen's state (#727).
  clone.querySelectorAll('.report-sym').forEach((node) => {
    node.classList.remove('report-sym--tip-off', 'report-sym--tip-left', 'report-sym--tip-right');
    node.removeAttribute('style');
  });
  const html = doc.documentElement;
  const lang = escapeHtml(html.getAttribute('lang') ?? 'en');
  const dir = escapeHtml(html.getAttribute('dir') ?? 'ltr');
  return `<!doctype html>
<html lang="${lang}" dir="${dir}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
<style>${pageStyles(doc)}</style>
</head>
<body>
<main class="legacy-main">
${clone.outerHTML}
<p class="muted report-snapshot-note">${escapeHtml(note)}</p>
</main>
</body>
</html>
`;
}

const PHASE_SYMBOL_URL = /url\(\s*["']?(\/static\/img\/phases\/[\w-]+\.svg)["']?\s*\)/g;

/** `html` with the phase symbols its styles name by address put into the file, so they also
 *  show when it is opened from disk. A symbol that cannot be read in time keeps its address:
 *  the file is saved without it. */
export async function embedPhaseSymbols(html: string): Promise<string> {
  const paths = new Set(Array.from(html.matchAll(PHASE_SYMBOL_URL), (match) => match[1]!));
  const embedded = new Map<string, string>();
  await Promise.all(Array.from(paths, async (path) => {
    try {
      const response = await fetch(path, {signal: AbortSignal.timeout(3000)});
      // Base64 needs no quotes, so it cannot end an attribute wherever the address stood.
      if (response.ok) embedded.set(path, `url(data:image/svg+xml;base64,${btoa(await response.text())})`);
    } catch {
      // Offline or too slow: the report matters more than its symbols.
    }
  }));
  return html.replace(PHASE_SYMBOL_URL, (address, path: string) => embedded.get(path) ?? address);
}

export function downloadFile(content: string, filename: string, type: string) {
  const url = URL.createObjectURL(new Blob([content], {type}));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** The browser's print dialog, where "Save as PDF" makes the PDF; every "more" is opened
 *  first so the printout holds the whole report, and closed again afterwards. */
export function printReport(root: HTMLElement) {
  const closed = Array.from(root.querySelectorAll('details:not([open])'));
  closed.forEach((node) => node.setAttribute('open', ''));
  try {
    globalThis.print();
  } finally {
    closed.forEach((node) => node.removeAttribute('open'));
  }
}
