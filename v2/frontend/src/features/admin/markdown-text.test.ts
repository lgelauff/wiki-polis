import {expect, test} from 'vitest';
import {DOMParser as PMDOMParser} from 'prosemirror-model';
import {EditorState, TextSelection} from 'prosemirror-state';
import {docToMarkdown, hasTypedHtml, insertBreak, isAllowedLink, linkDestination, markdownToDoc, textSchema} from './markdown-text';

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
  for (const href of ['https://example.org', 'http://example.org', 'mailto:a@example.org', '/about', '#closing']) {
    expect(isAllowedLink(href), href).toBe(true);
  }
  // "example.org" and "page" would be read as paths on this site; "//host" leaves the site unseen.
  for (const href of ['javascript:alert(1)', 'JAVASCRIPT:x', 'data:text/html,x', 'vbscript:x', '', '  ', 'example.org', 'page', '//example.org', 'https:', 'localhost:8080/x']) {
    expect(isAllowedLink(href), href).toBe(false);
  }
});

test('an empty text is one empty paragraph and writes back empty', () => {
  expect(markdownToDoc('').childCount).toBe(1);
  expect(roundTrip('')).toBe('');
});

test('a list made in the editor is written without blank lines between its items', () => {
  const item = (text: string) => textSchema.node('list_item', null, [textSchema.node('paragraph', null, [textSchema.text(text)])]);
  const doc = textSchema.node('doc', null, [textSchema.node('bullet_list', null, [item('a'), item('b')])]);
  expect(docToMarkdown(doc)).toBe('- a\n- b');
});

test('a list nested in a numbered item stays nested, also past item 9', () => {
  // The text's own leading space is trimmed, so " 9." comes back as "9.", which is the same list.
  for (const [markdown, expected] of [['1. a\n   - b', '1. a\n   - b'], [' 9. nine\n10. ten\n    - under ten', '9. nine\n10. ten\n    - under ten']] as const) {
    expect(roundTrip(markdown), markdown).toBe(expected);
  }
  expect(markdownToDoc('1. a\n   - b').firstChild?.firstChild?.lastChild?.type).toBe(textSchema.nodes.bullet_list);
  const ten = markdownToDoc('9. nine\n10. ten\n    - under ten').firstChild;
  expect(ten?.childCount).toBe(2);
  expect(ten?.lastChild?.lastChild?.type).toBe(textSchema.nodes.bullet_list);
});

test('line breaks in a row are written as one, never as a blank line', () => {
  const br = () => textSchema.nodes.hard_break.create();
  const doc = textSchema.node('doc', null, [textSchema.node('paragraph', null, [textSchema.text('a'), br(), br(), textSchema.text('b')])]);
  expect(docToMarkdown(doc)).toBe('a\nb');
});

test('a second Shift-Enter right after a line break starts a new paragraph or list item', () => {
  for (const [markdown, expected] of [['Hello', 'Hello\n\nx'], ['- Hello', '- Hello\n- x']] as const) {
    let state = EditorState.create({doc: markdownToDoc(markdown)});
    state = state.apply(state.tr.setSelection(TextSelection.atEnd(state.doc)));
    const press = () => { insertBreak(state, (transaction) => { state = state.apply(transaction); }); };
    press();
    expect(docToMarkdown(state.doc), markdown).toBe(markdown);
    press();
    state = state.apply(state.tr.insertText('x'));
    expect(docToMarkdown(state.doc), markdown).toBe(expected);
  }
});

test('typed HTML is found where the server would remove it, and only there', () => {
  // Catches the editor staying silent about tags the page drops, and a note for a plain "<".
  for (const markdown of ['Say <b>hello</b>', '<div>\nblock\n</div>', '- item <i>x</i>', 'a <br/> b']) {
    expect(hasTypedHtml(markdown), markdown).toBe(true);
  }
  for (const markdown of ['a < b and c > d', 'Hello **bold**', '[link](https://example.org)', '']) {
    expect(hasTypedHtml(markdown), markdown).toBe(false);
  }
});

test('a pasted link keeps its address only when the toolbar would accept it', () => {
  const pasted = (html: string) => {
    const host = document.createElement('div');
    host.innerHTML = html;
    return docToMarkdown(PMDOMParser.fromSchema(textSchema).parse(host));
  };
  expect(pasted('<p><a href="https://example.org">site</a></p>')).toBe('[site](https://example.org)');
  for (const href of ['javascript:alert(1)', 'data:text/html,x', '//example.org', 'example.org']) {
    expect(pasted(`<p><a href="${href}">site</a></p>`), href).toBe('site');
  }
});
