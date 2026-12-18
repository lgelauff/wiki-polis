import {expect, test} from 'vitest';
import {docToMarkdown, isAllowedLink, linkDestination, markdownToDoc, textSchema} from './markdown-text';

const roundTrip = (markdown: string) => docToMarkdown(markdownToDoc(markdown));

test('Markdown in the subset comes back as it was written', () => {
  for (const markdown of [
    'Hello **bold** and *italic*.',
    'Line one\nline two',
    'First paragraph\n\nSecond paragraph',
    '- one\n- two',
    '1. one\n2. two',
    '3. three\n4. four',
    'See [the site](https://example.org/page) now',
    '- item\n  more of the item',
  ]) expect(roundTrip(markdown), markdown).toBe(markdown);
});

test('a single line break is a hard break, written back without a backslash', () => {
  const paragraph = markdownToDoc('a\nb').firstChild;
  expect(paragraph?.childCount).toBe(3);
  expect(paragraph?.child(1).type).toBe(textSchema.nodes.hard_break);
  expect(roundTrip('a\nb')).toBe('a\nb');
});

test('formatting outside the subset stays text, escaped so the server shows it as typed', () => {
  expect(roundTrip('# not a heading')).toBe('\\# not a heading');
  expect(roundTrip('a * b _ c')).toBe('a \\* b \\_ c');
});

test('characters the server would read as HTML or an entity are escaped', () => {
  const doc = textSchema.node('doc', null, [textSchema.node('paragraph', null, [textSchema.text('<b>x</b> & y')])]);
  expect(docToMarkdown(doc)).toBe('\\<b\\>x\\</b\\> \\& y');
});

test('a link destination keeps characters that would end it encoded', () => {
  expect(linkDestination('https://example.org/a b(c)')).toBe('https://example.org/a%20b%28c%29');
  const link = textSchema.marks.link.create({href: 'https://example.org/a b'});
  const doc = textSchema.node('doc', null, [textSchema.node('paragraph', null, [textSchema.text('x', [link])])]);
  expect(docToMarkdown(doc)).toBe('[x](https://example.org/a%20b)');
});

test('only the link addresses the server keeps are accepted', () => {
  for (const href of ['https://example.org', 'http://example.org', 'mailto:a@example.org', '/about', 'page']) {
    expect(isAllowedLink(href), href).toBe(true);
  }
  for (const href of ['javascript:alert(1)', 'JAVASCRIPT:x', 'data:text/html,x', 'vbscript:x', '', '  ']) {
    expect(isAllowedLink(href), href).toBe(false);
  }
});

test('an empty text is one empty paragraph and writes back empty', () => {
  expect(markdownToDoc('').childCount).toBe(1);
  expect(roundTrip('')).toBe('');
});
