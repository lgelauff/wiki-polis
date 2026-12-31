import {useMessage} from '../../i18n/messages';
import {countCharacters, fitsLimit, MAX_CHARACTERS} from '../../text-rules';

/** Keep pasted text, even when it exceeds the visible or storage limit (#558).
 *  Empty is allowed while drafting, but cannot be submitted. */
export function statementLength(text: string, limit = MAX_CHARACTERS) {
  const count = countCharacters(text);
  const fits = fitsLimit(text, limit);
  return {count, fits, over: Math.max(0, count - limit), invalid: !fits && count > 0};
}

/** Announce a problem, without reading the whole counter on every keystroke. */
export function StatementCounter({length, id}: {length: ReturnType<typeof statementLength>; id: string}) {
  const msg = useMessage();
  return <span className="propose-charcount" id={id}>
    <span aria-live="polite" aria-atomic="true">
      {length.invalid && (length.over ? msg('conv-composer-over-limit', length.over) : msg('conv-composer-too-big'))}
    </span>
    {!length.invalid && msg('conv-composer-charcount', length.count)}
  </span>;
}
