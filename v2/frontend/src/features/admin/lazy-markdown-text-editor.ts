import {lazy} from 'react';

// Load ProseMirror only on admin pages that actually render a text editor.
export const MarkdownTextEditor = lazy(async () => {
  const {MarkdownTextEditor} = await import('./markdown-text-editor');
  return {default: MarkdownTextEditor};
});
