import {useEffect, useId, useState} from 'react';

import {useMessage} from '../../i18n/messages';

/** Whether this browser has shown the tips card before (#462). Only in the browser, as
 *  decided for the Explore bubbles; storage that cannot be read means "not yet", so the
 *  card shows. */
const SEEN_KEY = 'proto-writing-tips-seen';
/** A pause this long while writing brings one quiet "Need some tips?" (owner B9-1). */
export const NUDGE_AFTER_MS = 30_000;

const TIPS = ['conv-tips-one-claim', 'conv-tips-neutral', 'conv-tips-specific', 'conv-tips-statement'];

function seenBefore(): boolean {
  try {
    return globalThis.localStorage.getItem(SEEN_KEY) === '1';
  } catch {
    return false;
  }
}

function markSeen() {
  try {
    globalThis.localStorage.setItem(SEEN_KEY, '1');
  } catch { /* the card shows again next time; nothing else changes */ }
}

/** Writing tips inside the statement box (#462): open the first time someone writes, then
 *  folded behind a button. While folded, a pause in writing brings one quiet line that
 *  offers them, once. Ordinary content before the field, never a dialog: nothing here
 *  takes focus or moves the text box under the pointer. */
export function WritingTips({text}: {text: string}) {
  const msg = useMessage();
  const ids = useId();
  const [open, setOpen] = useState(() => !seenBefore());
  const [nudge, setNudge] = useState<'waiting' | 'shown' | 'done'>('waiting');

  // Seen once someone writes with the tips open: a composer opened and closed at once,
  // or a mount React repeats in development, leaves them open for next time.
  useEffect(() => {
    if (open && text !== '') markSeen();
  }, [open, text]);

  // Restarted by every change to the text: a pause, not the time since opening.
  useEffect(() => {
    if (open || nudge !== 'waiting') return undefined;
    const timer = setTimeout(() => setNudge('shown'), NUDGE_AFTER_MS);
    return () => clearTimeout(timer);
  }, [open, nudge, text]);

  function show() {
    setOpen(true);
    setNudge('done');
  }

  return (
    <div className="writing-tips">
      <button type="button" className="writing-tips-toggle" aria-expanded={open}
        aria-controls={`${ids}-tips`} onClick={() => (open ? setOpen(false) : show())}>
        {open ? msg('conv-tips-hide') : msg('conv-tips-show')}
      </button>
      <div id={`${ids}-tips`} hidden={!open}>
        <ul className="writing-tips-list">
          {TIPS.map((key) => <li key={key}>{msg(key)}</li>)}
        </ul>
      </div>
      {/* The sentence alone is in the always-present polite region, so it is announced
          once when it appears, without the buttons; nothing takes the focus. */}
      <p className="writing-tips-nudge">
        <span aria-live="polite">{!open && nudge === 'shown' ? msg('conv-tips-nudge') : ''}</span>
        {!open && nudge === 'shown' && <>
          {' '}<button type="button" className="writing-tips-toggle" onClick={show}>{msg('conv-tips-show')}</button>{' '}
          <button type="button" className="writing-tips-dismiss" onClick={() => setNudge('done')}>
            {msg('conv-tips-nudge-dismiss')}
          </button>
        </>}
      </p>
    </div>
  );
}
