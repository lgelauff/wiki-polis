/** The published report as one self-contained HTML file (#759).
 *
 *  The report the page shows is the copy the server stored at publication, so the file is
 *  that copy as this reader sees it, in their language. It is made from the page itself:
 *  the rendered report, every "more" opened, links made absolute, the page's styles
 *  inlined, no script. Nothing is sent to the server. */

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
  expandDetails(clone);
  clone.querySelectorAll('a[href]').forEach((node) => {
    node.setAttribute('href', new URL(node.getAttribute('href')!, doc.location.href).href);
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

// Restore only the disclosures this operation opened. A print button can also
// fire the browser's print events, so the two calls may be nested.
export function expandDetails(root: HTMLElement) {
  const closed = Array.from(root.querySelectorAll<HTMLDetailsElement>('details:not([open])'));
  closed.forEach((node) => { node.open = true; });
  return () => closed.forEach((node) => { node.open = false; });
}

export function printReport(root: HTMLElement) {
  const restore = expandDetails(root);
  try {
    globalThis.print();
  } finally {
    restore();
  }
}
