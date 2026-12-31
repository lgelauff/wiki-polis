import {useEffect, useId, useRef, useState} from 'react';

import {useMessage} from '../../i18n/messages';
import {HelpLink} from './help-card';

/** A pause this long while writing brings one quiet "Need some tips?" (owner B9-1). */
export const NUDGE_AFTER_MS = 30_000;

const TIPS = ['conv-tips-one-claim', 'conv-tips-neutral', 'conv-tips-specific', 'conv-tips-statement'];

/** The writing tips as one small pop-up per statement box (#711, replacing #462's "never a
 *  dialog"; owner, 2026-12-17). The "Writing tips" button carries it; the pause line and a
 *  check's finding open the same pop-up. Whatever opened it gets the focus back. */
export function useWritingTips(enabled = true) {
  const [open, setOpen] = useState(false);
  // Toggling tips off while the pop-up is open should leave it closed when re-enabled.
  useEffect(() => { if (!enabled) setOpen(false); }, [enabled]);
  const opener = useRef<HTMLElement | null>(null);
  const anchor = useRef<HTMLButtonElement>(null);
  function show(from: HTMLElement | null = anchor.current) {
    opener.current = from;
    setOpen(true);
  }
  function hide() {
    setOpen(false);
    // The pause line takes its button away once it has been used: back to "Writing tips".
    (opener.current?.isConnected ? opener.current : anchor.current)?.focus();
  }
  return {open, show, hide, anchor};
}

export type WritingTipsState = ReturnType<typeof useWritingTips>;

/** "Writing tips", and the pop-up it opens. The pop-up sits above the button, so it never
 *  covers the text box, and it is not modal: the page stays usable around it. It closes
 *  with Esc (also once the focus has left it), a click outside it or its close button. */
export function WritingTipsButton({tips}: {tips: WritingTipsState}) {
  const msg = useMessage();
  const ids = useId();
  const popup = useRef<HTMLDivElement>(null);
  const {open, hide, anchor} = tips;
  // The listener below is added once per opening; it must call the current hide.
  const hideRef = useRef(hide);
  hideRef.current = hide;

  useEffect(() => {
    if (!open) return undefined;
    popup.current?.focus();
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!popup.current?.contains(target) && !anchor.current?.contains(target)) hideRef.current();
    };
    // Esc inside the pop-up is handled on the pop-up itself; this catches Esc after Tab
    // has taken the focus out of it, which would otherwise leave it open.
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') hideRef.current(); };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open, anchor]);

  return (
    <span className="writing-tips-anchor">
      <button type="button" ref={anchor} className="writing-tips-toggle" aria-expanded={open}
        aria-controls={open ? `${ids}-tips` : undefined}
        onClick={(event) => (open ? hide() : tips.show(event.currentTarget))}>
        {msg('conv-writing-tips')}
      </button>
      {open && (
        <div id={`${ids}-tips`} ref={popup} className="writing-tips-popup" role="dialog"
          aria-labelledby={`${ids}-title`} tabIndex={-1}
          onKeyDown={(event) => { if (event.key === 'Escape') { event.stopPropagation(); hide(); } }}>
          <p id={`${ids}-title`} className="writing-tips-popup-title">{msg('conv-writing-tips')}</p>
          <ul className="writing-tips-list">
            {TIPS.map((key) => <li key={key}>{msg(key)}</li>)}
          </ul>
          <HelpLink topic="statements" />{' '}
          <button type="button" className="writing-tips-close" onClick={hide}>{msg('base-dismiss')}</button>
        </div>
      )}
    </span>
  );
}

/** After a pause in writing, one quiet line that offers the tips, once (owner B9-1). It
 *  opens the same pop-up as "Writing tips". Nothing here takes the focus. */
export function WritingTipsNudge({text, tips, paused = false}: {text: string; tips: WritingTipsState; paused?: boolean}) {
  const msg = useMessage();
  const [nudge, setNudge] = useState<'waiting' | 'shown' | 'done'>('waiting');

  // Restarted by every change to the text: a pause, not the time since opening.
  useEffect(() => {
    if (paused || tips.open || nudge !== 'waiting') return undefined;
    const timer = setTimeout(() => setNudge('shown'), NUDGE_AFTER_MS);
    return () => clearTimeout(timer);
  }, [paused, tips.open, nudge, text]);
  // Opened some other way: the offer is no longer needed.
  useEffect(() => { if (tips.open) setNudge((state) => (state === 'shown' ? 'done' : state)); }, [tips.open]);

  const shown = !paused && nudge === 'shown' && !tips.open;
  return (
    // The sentence alone is in the always-present polite region, so it is announced once
    // when it appears, without the buttons.
    <p className="writing-tips-nudge">
      <span aria-live="polite">{shown ? msg('conv-tips-nudge') : ''}</span>
      {shown && <>
        {' '}<OpenTips tips={tips} onOpen={() => setNudge('done')} />{' '}
        <button type="button" className="writing-tips-dismiss" onClick={() => setNudge('done')}>
          {msg('conv-tips-nudge-dismiss')}
        </button>
      </>}
    </p>
  );
}

/** "Writing tips" as a second way into the same pop-up: the pause line and a check's
 *  finding. Focus comes back here when the pop-up closes. */
export function OpenTips({tips, onOpen}: {tips: WritingTipsState; onOpen?: () => void}) {
  const msg = useMessage();
  return (
    <button type="button" className="writing-tips-toggle"
      onClick={(event) => { onOpen?.(); tips.show(event.currentTarget); }}>
      {msg('conv-writing-tips')}
    </button>
  );
}

