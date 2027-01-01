import type {components} from '../../api/schema';
import {InternalLink} from '../../internal-link';
import {useMessage} from '../../i18n/messages';

type Groups = components['schemas']['ConversationGroups'];

const actions = [
  ['explore', 'explore', 'home-tasks-explore'],
  ['contribute', 'arguments', 'home-tasks-contribute'],
  ['rate', 'arguments', 'home-tasks-rate'],
  ['reasons', 'arguments', 'home-tasks-reasons'],
  ['informed', 'informedVoting', 'home-tasks-informed'],
] as const;

/** Only known, unfinished work is listed. An unavailable count leaves the
 * consultation in the normal list. A disclosure decision is never an overdue task. */
export function ParticipantTasks({groups}: {groups: Groups}) {
  const msg = useMessage();
  const items = groups.needsAttention.flatMap((card) =>
    actions.flatMap(([task, link, key]) => {
      const count = card.tasks?.[task];
      const href = card.links[link];
      if (!count || !href) return [];
      return [<li key={card.slug + '-' + task}>
        <InternalLink href={href}><bdi>{card.title}</bdi> · {msg(key, count)}</InternalLink>
      </li>];
    }));
  const choices = groups.archived.flatMap(({slug, title, reveal, links}) => {
    if (reveal?.state !== 'open' || !links.identityReveal) return [];
    return [<li key={slug}>
      <InternalLink href={links.identityReveal}><bdi>{title}</bdi> · {reveal.daysRemaining <= 0
        ? msg('home-chip-reveal-today') : msg('home-chip-reveal-days', reveal.daysRemaining)}</InternalLink>
    </li>];
  });
  return <>
    {items.length > 0 && <section className="home-section">
      <h2 className="home-section-label">{msg('home-tasks-heading')}</h2>
      <ul>{items}</ul>
    </section>}
    {choices.length > 0 && <section className="home-section">
      <h2 className="home-section-label">{msg('home-tasks-optional')}</h2>
      <p>{msg('home-tasks-no-action')}</p>
      <ul>{choices}</ul>
    </section>}
  </>;
}
