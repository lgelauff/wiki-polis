// The Markdown subset of an intro or closing text (#631), as a ProseMirror document.
// Paragraphs, line breaks, bold, italic, links, bulleted and numbered lists: the same subset
// the server renders (services/markdown_text.py). Anything else stays text.
import MarkdownIt from 'markdown-it';
import type Token from 'markdown-it/lib/token.mjs';
import {Schema, type Mark, type Node as PMNode} from 'prosemirror-model';
import {MarkdownParser, MarkdownSerializer, type MarkdownSerializerState} from 'prosemirror-markdown';

export const textSchema = new Schema({
  nodes: {
    doc: {content: 'block+'},
    paragraph: {content: 'inline*', group: 'block', parseDOM: [{tag: 'p'}], toDOM: () => ['p', 0]},
    bullet_list: {content: 'list_item+', group: 'block', attrs: {tight: {default: true}}, parseDOM: [{tag: 'ul'}], toDOM: () => ['ul', 0]},
    ordered_list: {
      content: 'list_item+', group: 'block', attrs: {order: {default: 1}, tight: {default: true}},
      parseDOM: [{tag: 'ol', getAttrs: (dom) => ({order: Number((dom as HTMLElement).getAttribute('start') ?? 1)})}],
      toDOM: (node) => (node.attrs.order === 1 ? ['ol', 0] : ['ol', {start: node.attrs.order}, 0]),
    },
    list_item: {content: 'paragraph block*', defining: true, parseDOM: [{tag: 'li'}], toDOM: () => ['li', 0]},
    text: {group: 'inline'},
    hard_break: {inline: true, group: 'inline', selectable: false, parseDOM: [{tag: 'br'}], toDOM: () => ['br']},
  },
  marks: {
    em: {parseDOM: [{tag: 'em'}, {tag: 'i'}], toDOM: () => ['em', 0]},
    strong: {parseDOM: [{tag: 'strong'}, {tag: 'b'}], toDOM: () => ['strong', 0]},
    link: {
      attrs: {href: {}, title: {default: null}}, inclusive: false,
      parseDOM: [{tag: 'a[href]', getAttrs: (dom) => ({href: (dom as HTMLElement).getAttribute('href'), title: (dom as HTMLElement).getAttribute('title')})}],
      // Inside the editor a link is not followed on click; the href is only shown.
      toDOM: (mark) => ['a', {href: mark.attrs.href, title: mark.attrs.title, rel: 'noopener'}, 0],
    },
  },
});

// The same markdown-it set-up as the server: only the subset's rules, typed HTML not read as HTML.
function subsetMarkdownIt(): MarkdownIt {
  return new MarkdownIt('zero', {breaks: true, html: false}).enable([
    'list', 'paragraph', 'newline', 'escape', 'emphasis', 'link', 'autolink', 'entity',
  ]);
}

// markdown-it marks the paragraphs of a list without blank lines between its items as hidden.
function listIsTight(tokens: Token[], index: number): boolean {
  for (const token of tokens.slice(index + 1)) {
    if (token.type !== 'list_item_open') return token.hidden;
  }
  return false;
}

const parser = new MarkdownParser(textSchema, subsetMarkdownIt(), {
  paragraph: {block: 'paragraph'},
  list_item: {block: 'list_item'},
  bullet_list: {block: 'bullet_list', getAttrs: (_token, tokens, index) => ({tight: listIsTight(tokens, index)})},
  ordered_list: {block: 'ordered_list', getAttrs: (token, tokens, index) => ({order: Number(token.attrGet('start') ?? 1), tight: listIsTight(tokens, index)})},
  hardbreak: {node: 'hard_break'},
  softbreak: {node: 'hard_break'},
  em: {mark: 'em'},
  strong: {mark: 'strong'},
  link: {mark: 'link', getAttrs: (token) => ({href: token.attrGet('href'), title: token.attrGet('title') || null})},
});

function listItems(state: MarkdownSerializerState, node: PMNode, marker: (index: number) => string) {
  state.renderList(node, '  ', marker);
}

const serializer = new MarkdownSerializer({
  doc: (state, node) => state.renderContent(node),
  paragraph: (state, node) => { state.renderInline(node); state.closeBlock(node); },
  bullet_list: (state, node) => listItems(state, node, () => '- '),
  ordered_list: (state, node) => {
    const start = node.attrs.order as number;
    listItems(state, node, (index) => `${start + index}. `);
  },
  list_item: (state, node) => state.renderContent(node),
  text: (state, node) => state.text(node.text ?? ''),
  // A single line break is a line break in this subset (breaks: true), so no backslash is needed.
  hard_break: (state, node, parent, index) => {
    for (let i = index + 1; i < parent.childCount; i++) {
      if (parent.child(i).type !== node.type) { state.write('\n'); return; }
    }
  },
}, {
  em: {open: '*', close: '*', mixable: true, expelEnclosingWhitespace: true},
  strong: {open: '**', close: '**', mixable: true, expelEnclosingWhitespace: true},
  link: {
    open: '[',
    close: (_state: MarkdownSerializerState, mark: Mark) => `](${linkDestination(mark.attrs.href as string)}${mark.attrs.title ? ` "${String(mark.attrs.title).replace(/"/g, '\\"')}"` : ''})`,
  },
}, {
  // Typed < > & stay text: the server would otherwise read them as HTML or an entity.
  escapeExtraCharacters: /[<>&]/g,
});

// Characters that would end or break a link destination are percent-encoded, as the migration does.
export function linkDestination(href: string): string {
  return href.replace(/[\\ \t\n\r()<>]/g, (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0')}`);
}

export function markdownToDoc(markdown: string): PMNode {
  return parser.parse(markdown) ?? textSchema.node('doc', null, [textSchema.node('paragraph')]);
}

export function docToMarkdown(doc: PMNode): string {
  return serializer.serialize(doc).trim();
}

// Only addresses the server keeps (services/markdown_text.py): http, https, mailto, relative.
export function isAllowedLink(href: string): boolean {
  const trimmed = href.trim();
  if (trimmed === '') return false;
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(trimmed);
  return scheme === null || ['http', 'https', 'mailto'].includes((scheme[1] ?? '').toLowerCase());
}
