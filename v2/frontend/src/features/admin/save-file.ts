/** Hand a file to the browser's own download, under the
 *  server's name for it. The object URL is released a second later. */
export function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  // Not at once: some browsers start the download only after this task ends.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
