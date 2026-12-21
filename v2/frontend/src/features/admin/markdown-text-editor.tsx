// The editor for a consultation's intro and closing text (#631 part b): two tabs, Markdown
// and Rich text, that edit the same Markdown. The Markdown tab is the plain box it always was;
// the Rich text tab is a ProseMirror editor limited to the subset (markdown-text.ts).
import {useEffect, useId, useRef, useState, type KeyboardEvent} from 'react';
import {baseKeymap, toggleMark} from 'prosemirror-commands';
import {history, redo, undo} from 'prosemirror-history';
import {keymap} from 'prosemirror-keymap';
import type {MarkType, NodeType} from 'prosemirror-model';
import {liftListItem, sinkListItem, splitListItem, wrapInList} from 'prosemirror-schema-list';
import {EditorState, TextSelection, type Command} from 'prosemirror-state';
import {EditorView} from 'prosemirror-view';
import {useMessage} from '../../i18n/messages';
import {docToMarkdown, hasTypedHtml, insertBreak, isAllowedLink, markdownToDoc, textSchema} from './markdown-text';

type Mode = 'markdown' | 'rich';

export function MarkdownTextEditor({label, value, onChange, rows}: {
  label: string;
  value: string;
  onChange: (markdown: string) => void;
  rows: number;
}) {
  const msg = useMessage();
  const id = useId();
  const [mode, setMode] = useState<Mode>('markdown');
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const modes: Mode[] = ['markdown', 'rich'];
  const tabLabels: Record<Mode, string> = {markdown: msg('mdeditor-tab-markdown'), rich: msg('mdeditor-tab-rich')};
  const keyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const current = modes.indexOf(mode);
    const forward = (event.key === 'ArrowRight') !== (getComputedStyle(event.currentTarget).direction === 'rtl');
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? modes.length - 1 : (current + (forward ? 1 : modes.length - 1)) % modes.length;
    setMode(modes[next] ?? 'markdown');
    tabs.current[next]?.focus();
  };
  return (
    <div className="md-editor admin-field">
      <span id={`${id}-label`} className="md-editor-label">{label}</span>
      <div className="md-editor-tabs" role="tablist" aria-labelledby={`${id}-label`} onKeyDown={keyDown}>
        {modes.map((tab, index) => (
          <button
            key={tab}
            type="button"
            ref={(element) => { tabs.current[index] = element; }}
            id={`${id}-tab-${tab}`}
            role="tab"
            aria-selected={mode === tab}
            aria-controls={`${id}-panel`}
            tabIndex={mode === tab ? 0 : -1}
            className={`md-editor-tab${mode === tab ? ' md-editor-tab--active' : ''}`}
            onClick={() => setMode(tab)}
          >{tabLabels[tab]}</button>
        ))}
      </div>
      <div id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-tab-${mode}`}>
        {mode === 'markdown'
          ? <textarea aria-labelledby={`${id}-label`} dir="auto" rows={rows} value={value} onChange={(event) => onChange(event.target.value)} />
          : <RichTextEditor labelId={`${id}-label`} value={value} onChange={onChange} />}
      </div>
      {/* The editor shows typed HTML as text; the page drops its tags. */}
      {hasTypedHtml(value) && <p className="md-editor-note">{msg('mdeditor-html-removed')}</p>}
    </div>
  );
}

function markActive(state: EditorState, type: MarkType): boolean {
  const {from, $from, to, empty} = state.selection;
  if (empty) return Boolean(type.isInSet(state.storedMarks ?? $from.marks()));
  return state.doc.rangeHasMark(from, to, type);
}

function inList(state: EditorState, type: NodeType): boolean {
  const {$from} = state.selection;
  for (let depth = $from.depth; depth > 0; depth--) {
    const node = $from.node(depth);
    if (node.type === textSchema.nodes.bullet_list || node.type === textSchema.nodes.ordered_list) return node.type === type;
  }
  return false;
}

// A list button turns the list off when the cursor is in that kind of list, and on otherwise.
function toggleList(type: NodeType): Command {
  return (state, dispatch) => {
    if (inList(state, type)) return liftListItem(textSchema.nodes.list_item)(state, dispatch);
    return wrapInList(type)(state, dispatch);
  };
}

function linkRange(state: EditorState): {from: number; to: number} | null {
  const type = textSchema.marks.link;
  const {$from, from, to, empty} = state.selection;
  if (!empty) return state.doc.rangeHasMark(from, to, type) ? {from, to} : null;
  const mark = type.isInSet($from.marks());
  if (!mark) return null;
  // Widen the empty selection to the whole linked text around the cursor.
  const parent = $from.parent;
  const start = $from.start();
  let rangeFrom = -1;
  let rangeTo = -1;
  let found = false;
  let done = false;
  parent.forEach((child, offset) => {
    if (done) return;
    const childFrom = start + offset;
    const childTo = childFrom + child.nodeSize;
    if (mark.isInSet(child.marks)) {
      if (rangeTo !== childFrom) rangeFrom = childFrom;
      rangeTo = childTo;
      if (childFrom <= $from.pos && $from.pos <= childTo) found = true;
    } else if (found) {
      done = true;
    } else {
      rangeFrom = -1;
      rangeTo = -1;
    }
  });
  if (!found) return null;
  return rangeFrom === -1 ? null : {from: rangeFrom, to: rangeTo};
}

function RichTextEditor({labelId, value, onChange}: {labelId: string; value: string; onChange: (markdown: string) => void}) {
  const msg = useMessage();
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const changed = useRef(onChange);
  changed.current = onChange;
  // The Markdown this editor last wrote, or read when it opened.
  const written = useRef(value);
  const [, setTick] = useState(0);
  const [linkForm, setLinkForm] = useState<{address: string; invalid: boolean} | null>(null);
  const id = useId();

  useEffect(() => {
    if (!host.current) return;
    const created = new EditorView(host.current, {
      state: EditorState.create({
        doc: markdownToDoc(value),
        plugins: [
          history(),
          keymap({
            'Mod-z': undo, 'Shift-Mod-z': redo, 'Mod-y': redo,
            'Mod-b': toggleMark(textSchema.marks.strong), 'Mod-i': toggleMark(textSchema.marks.em),
            'Enter': splitListItem(textSchema.nodes.list_item), 'Shift-Enter': insertBreak,
            'Mod-[': liftListItem(textSchema.nodes.list_item), 'Mod-]': sinkListItem(textSchema.nodes.list_item),
          }),
          keymap(baseKeymap),
        ],
      }),
      attributes: {'role': 'textbox', 'aria-multiline': 'true', 'aria-labelledby': labelId, 'class': 'md-editor-rich', 'dir': 'auto'},
      dispatchTransaction(transaction) {
        const next = created.state.apply(transaction);
        created.updateState(next);
        // Only a real edit rewrites the stored Markdown; opening the tab leaves it as typed.
        if (transaction.docChanged) {
          written.current = docToMarkdown(next.doc);
          changed.current(written.current);
        }
        setTick((tick) => tick + 1);
      },
    });
    view.current = created;
    return () => { created.destroy(); view.current = null; };
    // The editor reads the Markdown when the tab opens; the effect below follows later changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [labelId]);

  // A text replaced from outside while the tab is open (a reset, or the saved text coming
  // back from the server) is read again, so the next keystroke does not overwrite it.
  useEffect(() => {
    const current = view.current;
    if (!current || value === written.current) return;
    written.current = value;
    current.updateState(EditorState.create({doc: markdownToDoc(value), plugins: current.state.plugins}));
    setTick((tick) => tick + 1);
  }, [value]);

  const run = (command: Command) => {
    const current = view.current;
    if (!current) return;
    command(current.state, current.dispatch);
    current.focus();
  };
  const state = view.current?.state;
  const linkAt = state ? linkRange(state) : null;

  const applyLink = () => {
    const current = view.current;
    if (!current || !linkForm) return;
    const address = linkForm.address.trim();
    if (!isAllowedLink(address)) { setLinkForm({...linkForm, invalid: true}); return; }
    const mark = textSchema.marks.link.create({href: address});
    const {from, to, empty} = current.state.selection;
    const transaction = empty
      ? current.state.tr.insert(from, textSchema.text(address, [mark]))
      : current.state.tr.addMark(from, to, mark);
    current.dispatch(transaction.setSelection(TextSelection.create(transaction.doc, empty ? from + address.length : to)).scrollIntoView());
    setLinkForm(null);
    current.focus();
  };
  const linkButton = () => {
    const current = view.current;
    if (!current) return;
    if (linkAt) {
      current.dispatch(current.state.tr.removeMark(linkAt.from, linkAt.to, textSchema.marks.link));
      current.focus();
      return;
    }
    setLinkForm({address: '', invalid: false});
  };

  const tool = (label: string, pressed: boolean, onPress: () => void) => (
    <button type="button" className="md-editor-tool" aria-pressed={pressed} onMouseDown={(event) => event.preventDefault()} onClick={onPress}>{label}</button>
  );
  return (
    <div className="md-editor-rich-wrap">
      <div className="md-editor-toolbar" role="toolbar" aria-label={msg('mdeditor-toolbar')}>
        {tool(msg('mdeditor-bold'), Boolean(state && markActive(state, textSchema.marks.strong)), () => run(toggleMark(textSchema.marks.strong)))}
        {tool(msg('mdeditor-italic'), Boolean(state && markActive(state, textSchema.marks.em)), () => run(toggleMark(textSchema.marks.em)))}
        {tool(msg('mdeditor-link'), linkAt !== null, linkButton)}
        {tool(msg('mdeditor-bullet-list'), Boolean(state && inList(state, textSchema.nodes.bullet_list)), () => run(toggleList(textSchema.nodes.bullet_list)))}
        {tool(msg('mdeditor-numbered-list'), Boolean(state && inList(state, textSchema.nodes.ordered_list)), () => run(toggleList(textSchema.nodes.ordered_list)))}
      </div>
      {linkForm && (
        <div className="md-editor-link-form">
          <label>{msg('mdeditor-link-address')}
            <input
              type="text" inputMode="url" dir="ltr" autoFocus value={linkForm.address}
              aria-invalid={linkForm.invalid} aria-describedby={linkForm.invalid ? `${id}-link-error` : undefined}
              onChange={(event) => setLinkForm({address: event.target.value, invalid: false})}
              onKeyDown={(event) => {
                if (event.key === 'Enter') { event.preventDefault(); applyLink(); }
                if (event.key === 'Escape') { event.preventDefault(); setLinkForm(null); view.current?.focus(); }
              }}
            />
          </label>
          {linkForm.invalid && <p id={`${id}-link-error`} className="md-editor-link-error">{msg('mdeditor-link-invalid')}</p>}
          <button type="button" className="admin-button admin-button--primary" onClick={applyLink}>{msg('mdeditor-link-insert')}</button>
          <button type="button" className="admin-button" onClick={() => { setLinkForm(null); view.current?.focus(); }}>{msg('common-cancel')}</button>
        </div>
      )}
      <div ref={host} />
    </div>
  );
}
