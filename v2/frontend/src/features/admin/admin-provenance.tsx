import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {InternalLink} from '../../internal-link';
import {displayStatementNumber} from '../../statement-number';

type Provenance = NonNullable<components['schemas']['AdminStatement']['provenance']>;

/** Where a derived statement came from, the same on Content › Statements, the moderation
 *  Queue and Moderation › Featured: "↳ #N", then each similarity score, as muted text with
 *  what it means on hover. `linked` makes "↳ #N" a jump to the source's row
 *  (`#statement-N`) when that row is on screen; `href` makes it a link to another page that
 *  shows it (the Queue's to Content › Statements, which opens on that row). Otherwise there
 *  is nothing to jump to and it is text. */
export function StatementProvenance({provenance, linked = false, href}: {
  provenance: Provenance; linked?: boolean; href?: string | undefined;
}) {
  const msg = useMessage();
  const id = provenance.derivedFromId;
  // The model names and scores are data, not copy.
  const title = msg('admin-provenance-title', displayStatementNumber(id))
    + provenance.scores.map((score) => ` ${score.model} ${score.value.toFixed(2)}.`).join('');
  const marker = (
    <>
      <span className="sr-only">{msg('admin-provenance-aria', displayStatementNumber(id))}</span>
      <span aria-hidden="true">{`↳ #${displayStatementNumber(id)}`}</span>
    </>
  );
  return (
    <span className="admin-row__source" title={title}>
      {' '}
      {href ? <InternalLink href={href}>{marker}</InternalLink>
        : linked ? <a href={`#statement-${id}`}>{marker}</a> : marker}
      {provenance.scores.map((score) => (
        <span key={score.model}> · {score.model}&nbsp;{score.value.toFixed(2)}</span>
      ))}
    </span>
  );
}

/** How far a rewording is indented under "Based on" (#707): one step per rewording away
 *  from the family's original, at most three, so a long chain still fits a phone. A
 *  logical property, so it indents from the right in a right-to-left language. */
export function familyIndent(depth: number): {marginInlineStart?: string} {
  return depth > 0 ? {marginInlineStart: `${Math.min(depth, 3) * 1.25}rem`} : {};
}

/** The original of a family whose original is not on screen (in another list, or left out
 *  by a search), shown above the family's first row under "Based on" (#707). Text to read,
 *  not a row: it has no actions, and it is moderated on its own list. */
export function FamilyContext({original}: {original: {id: number; text: string}}) {
  const msg = useMessage();
  return (
    <div className="admin-row__context">
      {msg('admin-based-on-original-elsewhere')}{' '}
      {original.text}
      <span className="admin-row__suffix">{` #${displayStatementNumber(original.id)}`}</span>
    </div>
  );
}
