import {useEffect, useRef, useState} from 'react';
import {useMutation, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {informedVotingQuery, putInformedVote} from '../../api/queries';
import {InternalLink} from '../../internal-link';
import {useMessage, type Message} from '../../i18n/messages';
import {nodeSlot, withNodes} from '../../i18n/message-nodes';
import {maintenanceCopy} from '../../maintenance';
import {consentRefusalCopy, useClearedByConsent} from './practice-consent';
import {accessLostRefusalCopy} from './access-lost';
import {sideCopy} from './argument-mapping-panel';
import {PhaseMark, PhaseSymbol} from './phase-symbol';

type Workspace = components['schemas']['ConversationWorkspace'];
type Card = components['schemas']['InformedVotingCard'];
type Choice = components['schemas']['InformedVoteRequest']['choice'];

// `value` is only the rendered data-vote attribute — the wire payload is the
// `choice` string, mapped server-side. It still follows the Polis convention
// (-1 = agree) so the SPA and the legacy template emit identical DOM.
const voteValues: Array<{choice: Choice; value: number}> = [
  {choice: 'agree', value: -1},
  {choice: 'pass', value: 0},
  {choice: 'disagree', value: 1},
];

/** Button labels: the same present-tense messages as the Explore tab's buttons. */
function choiceLabel(msg: Message, choice: Choice): string {
  return choice === 'agree' ? msg('conv-vote-agree')
    : choice === 'disagree' ? msg('conv-vote-disagree')
      : msg('conv-vote-pass');
}

/** The confirmation once a vote is saved reports it, so it is past tense: "Agreed", not the
 *  button's "Agree". Separate messages, because the tense is the point of the difference. */
function recordedLabel(msg: Message, choice: Choice): string {
  return choice === 'agree' ? msg('conv-p6-voted-agree')
    : choice === 'disagree' ? msg('conv-p6-voted-disagree')
      : msg('conv-p6-voted-pass');
}

/** A card the participant can still answer. A card without vote controls (`canVote` false:
 *  its phase-6 statement does not exist yet) can never be answered, so no seek may stop on
 *  it and it does not count towards completion (#319). */
function stillToAnswer(card: Card, answered: Set<number>): boolean {
  return card.canVote && !answered.has(card.featuredStatementId);
}

function ArgumentSide({side, items}: {
  side: 'pro' | 'con';
  items: Card['arguments']['for'];
}) {
  const msg = useMessage();
  const visible = items.slice(0, 3);
  const more = items.slice(3);
  return (
    <div className={`p6-args-side p6-args-side--${side}`}>
      <h3 className="p6-args-side-header"><span className="at-col-sign" aria-hidden="true">{sideCopy[side].sign}</span>{side === 'pro' ? msg('conv-arg-col-for') : msg('conv-arg-col-against')}</h3>
      {items.length === 0 ? <p className="p6-args-empty">{msg('conv-p6-no-args')}</p> : <>
        {visible.map((argument) => <p className="p6-arg-item" key={argument.id}>{argument.body}</p>)}
        {more.length > 0 && <details className="p6-args-more">
          <summary>{msg('conv-p6-more', more.length)}</summary>
          {more.map((argument) => <p className="p6-arg-item" key={argument.id}>{argument.body}</p>)}
        </details>}
      </>}
    </div>
  );
}

// No pointer to preliminary results: they open with the Report phase, after this round
// (owner, 2026-10-13), so a participant finishing it never has a results tab beside it.
function Completion({workspace}: {workspace: Workspace}) {
  const msg = useMessage();
  const deliberationOpen = workspace.tabs.some((tab) => tab.key === 'vote' || tab.key === 'arguments');
  return (
    <div className="p6-done">
      {/* Focusable so that finishing the deck can move focus here: the vote button that
          had it is gone with the deck. */}
      <h2 className="p6-done-heading" tabIndex={-1}>{msg('conv-p6-done-heading')}</h2>
      {/* The tabs, and so this panel, exist only while the consultation is open; a closed
          one renders ClosedWorkspace instead (#402). */}
      <p className="p6-done-text">{deliberationOpen ? msg('conv-p6-done-open') : msg('conv-p6-done-willpublish')}</p>
      {workspace.reveal?.state === 'open' ? (
        <p className="p6-done-reveal p6-done-reveal--open">{withNodes(msg('conv-p6-reveal-recorded', nodeSlot(0)), <strong>{workspace.viewer.pseudonym}</strong>)} {withNodes(msg('conv-p6-reveal-open', nodeSlot(0)), <InternalLink href={`/c/${workspace.slug}/reveal`}>{msg('conv-p6-reveal-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink>)}</p>
      ) : workspace.reveal?.state !== 'revealed' && workspace.reveal?.state !== 'expired' ? (
        <p className="p6-done-reveal">{withNodes(msg('conv-p6-reveal-recorded', nodeSlot(0)), <strong>{workspace.viewer.pseudonym}</strong>)} {msg('conv-p6-reveal-pending')}</p>
      ) : null}
    </div>
  );
}

export function LegacyInformedVotingPanel({workspace, csrfToken}: {
  workspace: Workspace;
  csrfToken: string;
}) {
  const msg = useMessage();
  const {data} = useSuspenseQuery(informedVotingQuery(workspace.slug));
  const queryClient = useQueryClient();
  // The current card is held by its id, not its position: a refetch can add, remove or
  // reorder cards, and a position then points at a different card (#319). Open on the
  // first card still to answer, so a participant who comes back mid-deck is not put back
  // on a card they already answered (#317). With every card answered this is null; the
  // completion panel is what shows then.
  const [currentId, setCurrentId] = useState<number | null>(
    () => data.cards.find((card) => card.canVote && !card.voted)?.featuredStatementId ?? null,
  );
  const [votes, setVotes] = useState<Record<number, Choice>>({});
  // Seed from the server, not from an empty set. The API already reports which cards
  // this participant has answered; starting empty threw that away and rendered an
  // answered deck as untouched, which is how a returning participant ends up voting
  // twice. The choice of an earlier visit is not seeded into `votes`: it is read from
  // the card on every render (`card.choice`, #327), so a refetch can bring it.
  const [terminalIds, setTerminalIds] = useState<Set<number>>(
    () => new Set(data.cards.filter((card) => card.voted).map((card) => card.featuredStatementId)),
  );
  const [networkErrorId, setNetworkErrorId] = useState<number | null>(null);
  // Likewise: a deck the participant already finished should open on its completion
  // panel rather than on card 1 of 3 with no sign anything happened. Worked out from the
  // deck on every render, not stored, so a refetch that brings a newly votable card
  // (a statement initialised mid-round) shows that card again.
  const done = data.cards.some((card) => card.canVote) && data.cards.every((card) => (
    !card.canVote || card.voted || terminalIds.has(card.featuredStatementId)
  ));
  // True only in the pause after the last answer, so its confirmation is seen before the
  // deck gives way to the completion panel.
  const [finishing, setFinishing] = useState(false);
  const advanceTimer = useRef<number | null>(null);
  // The card on screen, readable from the vote's response handler, which runs after any
  // render. A participant can press Previous or Next before the server answers; the
  // response must then not take them away from the card they chose.
  const shownId = useRef<number | null>(null);
  const firstOpenId = data.cards.find((card) => (
    card.canVote && !card.voted && !terminalIds.has(card.featuredStatementId)
  ))?.featuredStatementId ?? null;
  // A finished deck that a refetch reopens (a statement initialised mid-round) goes to the
  // card that reopened it, not to whichever card was current when it finished (#319).
  // Adjusted during render, as React advises for state derived from a change in props.
  const [wasDone, setWasDone] = useState(done);
  if (wasDone !== done) {
    setWasDone(done);
    if (!done && firstOpenId !== null) setCurrentId(firstOpenId);
  }
  // A current card the deck no longer holds (a statement unfeatured mid-session) gives way
  // to the first card still to answer, then to the first card: never to no card at all,
  // which would hide the navigation too (#319).
  const held = data.cards.findIndex((card) => card.featuredStatementId === currentId);
  const index = held >= 0 ? held : Math.max(0, data.cards.findIndex((card) => card.featuredStatementId === firstOpenId));
  // Navigation and its counter go over the cards that can be answered, the same cards the
  // progress counts, so "2 of 3" never disagrees with the progress beside it. A card without
  // vote controls is skipped, as every other seek skips it. A deck with no such card at all
  // falls back to every card, so it can still be read.
  const anyVotable = data.cards.some((card) => card.canVote);
  const reachable = data.cards.flatMap((card, position) => (!anyVotable || card.canVote ? [position] : []));
  const prevPosition = reachable.filter((position) => position < index).at(-1);
  const nextPosition = reachable.find((position) => position > index);
  const countOf = (position: number) => Math.max(1, reachable.filter((at) => at <= position).length);

  const shownNow = data.cards[index]?.featuredStatementId ?? null;
  useEffect(() => { shownId.current = shownNow; }, [shownNow]);

  useEffect(() => () => {
    if (advanceTimer.current !== null) globalThis.clearTimeout(advanceTimer.current);
  }, []);

  function showCard(id: number, moveFocus = true) {
    shownId.current = id;
    setCurrentId(id);
    globalThis.requestAnimationFrame(() => {
      const card = document.querySelector<HTMLElement>(`.p6-card[data-fs-id="${id}"]`);
      card?.scrollIntoView({behavior: globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
      if (moveFocus) card?.querySelector<HTMLElement>('[data-focus-anchor]')?.focus({preventScroll: true});
    });
  }

  /** Whether focus is still where the vote on card `id` left it: on that card, or nowhere
   *  (the page body). The pause before an advance is long enough for a participant to move
   *  focus elsewhere, and the advance must not take it back from them. */
  function focusStayedOn(id: number): boolean {
    const active = document.activeElement;
    return !active || active === document.body
      || active.closest(`.p6-card[data-fs-id="${id}"]`) !== null;
  }

  /** Previous or Next during the pause after a vote. The participant has chosen a card, so
   *  a pending advance must not take them away from it. The pause before the completion
   *  panel is left running: the deck is answered, and it gives way whichever card is shown. */
  function navigate(id: number) {
    if (!finishing && advanceTimer.current !== null) {
      globalThis.clearTimeout(advanceTimer.current);
      advanceTimer.current = null;
    }
    showCard(id);
  }

  const vote = useMutation({
    mutationFn: ({card, choice}: {card: Card; choice: Choice}) => (
      putInformedVote(workspace.slug, card.featuredStatementId, {choice}, csrfToken)
    ),
    onSuccess: (receipt) => {
      if (advanceTimer.current !== null) globalThis.clearTimeout(advanceTimer.current);
      const nextTerminal = new Set(terminalIds).add(receipt.featuredStatementId);
      setVotes((existing) => ({...existing, [receipt.featuredStatementId]: receipt.choice}));
      setTerminalIds(nextTerminal);
      setNetworkErrorId(null);
      // The cached deck still says this card is unvoted. Leaving the tab and coming back
      // re-seeds the panel from that cache on its first render, which put the participant
      // back on the card they had just answered (#317). Mark it answered in the cache at
      // once, so no tab switch can race a refetch, then let the server have the last word.
      const {queryKey} = informedVotingQuery(workspace.slug);
      queryClient.setQueryData(queryKey, (deck) => {
        if (!deck) return deck;
        const cards = deck.cards.map((card) => (
          card.featuredStatementId === receipt.featuredStatementId
            ? {...card, voted: true, choice: receipt.choice} : card
        ));
        // Counted as the server counts: only the cards that can be answered.
        const votable = cards.filter((card) => card.canVote);
        const completed = votable.filter((card) => card.voted).length;
        return {...deck, cards, progress: {
          ...deck.progress, completed, total: votable.length, remaining: votable.length - completed,
          allDone: votable.length > 0 && completed === votable.length,
        }};
      });
      void queryClient.invalidateQueries({queryKey});
      const from = receipt.featuredStatementId;
      const at = data.cards.findIndex((card) => card.featuredStatementId === from);
      const forward = data.cards.find((card, position) => position > at && stillToAnswer(card, nextTerminal));
      const wrapped = forward ?? data.cards.find((card) => stillToAnswer(card, nextTerminal));
      // Moved to another card before the server answered: they chose that card, as Previous
      // or Next during the pause does, so there is no advance to make.
      const movedAway = shownId.current !== from;
      if (wrapped && movedAway) {
        advanceTimer.current = null;
      } else if (wrapped) {
        const target = wrapped.featuredStatementId;
        advanceTimer.current = globalThis.setTimeout(() => showCard(target, focusStayedOn(from)), 400);
      } else {
        // The last answer: the deck gives way to the completion panel, after the same pause
        // as an advance so the confirmation badge is seen first.
        setFinishing(true);
        advanceTimer.current = globalThis.setTimeout(() => {
          // The cards go with the deck, so focus on any of them (the answered card, or one
          // Previous or Next showed during the pause) follows to the completion heading.
          const active = document.activeElement;
          const moveFocus = focusStayedOn(from) || active?.closest('.p6-card') != null;
          setFinishing(false);
          globalThis.requestAnimationFrame(() => {
            document.querySelector<HTMLElement>('.p6-done')?.scrollIntoView({behavior: globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
            if (moveFocus) document.querySelector<HTMLElement>('.p6-done-heading')?.focus({preventScroll: true});
          });
        }, 400);
      }
    },
    // Clear any previous failure before the new attempt, so a retry that succeeds
    // does not leave the error badge standing.
    onMutate: () => setNetworkErrorId(null),
    onError: (_error, variables) => setNetworkErrorId(variables.card.featuredStatementId),
  });
  useClearedByConsent(vote.error, () => { vote.reset(); setNetworkErrorId(null); });

  if (data.cards.length === 0) return <div className="landing-section"><p className="muted">{msg('conv-p6-none')}</p></div>;

  // A finished deck shows only its completion panel: card 1 with live vote buttons above
  // "You've given your informed opinion" invited overwriting a recorded vote (#319).
  return <>
    {(!done || finishing) && data.cards.map((card, position) => {
      // This visit's own choice first, then the answer of an earlier visit as the server
      // read it (#327). Both show the same way: the badge and the pressed button.
      const selected = votes[card.featuredStatementId] ?? card.choice ?? undefined;
      const error = networkErrorId === card.featuredStatementId;
      // An answer given in this visit, or a failed vote, is news and is announced at once.
      // An answer the server sent with the deck is not: it must not interrupt on load.
      const badgeRole = error || votes[card.featuredStatementId] ? 'alert' : 'status';
      // Answered in an earlier visit, but the server could not say which way (the
      // voting service's database was unavailable, or the vote has no bound identity).
      const answeredEarlier = !selected && !error && terminalIds.has(card.featuredStatementId);
      return <div className={`p6-card${position !== index ? ' p6-card--hidden' : ''}${selected ? ' p6-card--voted' : ''}${terminalIds.has(card.featuredStatementId) ? ' p6-card--done' : ''}`} data-fs-id={card.featuredStatementId} key={card.featuredStatementId}>
        <div tabIndex={-1} data-focus-anchor className="sr-only" />
        <div className="p6-card-header">
          {/* The tab names the phase, so the card shows only its symbol (#727). A single tab has
              no tab bar: the card then says the name itself. */}
          <span className="stmt-meta-left">{workspace.tabs.length > 1
            ? <PhaseSymbol phase="informed_voting" />
            : <><PhaseMark phase="informed_voting" />{msg('conv-p6-label')} ·</>} {msg('conv-of', countOf(position), reachable.length)}</span>
          {/* Error branch first. `selected` survives a failed re-vote, so testing it
              first makes the error unreachable once a card has been voted — and a
              rejected re-vote (a 409 on a paused round, which is the state the repair
              runbook puts the tool in) would silently keep showing the old choice. */}
          <span className={`p6-voted-badge${!error && selected ? ` p6-voted-badge--${selected}` : ''}`} role={badgeRole} hidden={!selected && !error}>{error ? accessLostRefusalCopy(msg, vote.error) ?? consentRefusalCopy(msg, vote.error) ?? maintenanceCopy(msg, vote.error) ?? msg('conv-p6-vote-failed') : <><span aria-hidden="true">✓</span> {selected ? recordedLabel(msg, selected) : null}</>}</span>
          {/* Answered before this visit, choice unknown. The badge above needs a known
              choice; this one only claims that a vote exists.
              Gated here rather than in CSS: the stylesheet is not loaded under test, so a
              CSS-only gate is both untestable and one typo away from claiming every
              untouched card is answered. */}
          <span className="p6-answered-note" id={`answered-${card.featuredStatementId}`}
                hidden={!answeredEarlier}><span aria-hidden="true">✓</span> {msg('conv-p6-already-voted')}</span>
        </div>
        <div className="p6-card-inner">
          <div className="p6-statement-col">
            {/* The statement heads its card: page <h1>, then this <h2>, then the "In favour"
                and "Against" <h3>s below it, so the outline skips no level (#157). */}
            <h2 className="p6-statement-text">{card.statement}</h2>
            {answeredEarlier && <p className="p6-answered-hint">
              {msg('conv-p6-already-voted-hint')}
            </p>}
            {card.canVote && <div className="vote-choice-row p6-vote-row"
                 aria-describedby={answeredEarlier ? `answered-${card.featuredStatementId}` : undefined}>
              {/* aria-pressed carries the recorded choice: without it the selection is
                  conveyed only by opacity, which no assistive technology reports. */}
              {voteValues.map((item) => <button type="button" className={`vote-choice btn-p6-vote${selected === item.choice ? ' p6-voted' : ''}`} data-vote={item.value} aria-pressed={selected ? selected === item.choice : undefined} disabled={vote.isPending && vote.variables?.card.featuredStatementId === card.featuredStatementId} onClick={() => vote.mutate({card, choice: item.choice})} key={item.choice}><span className={`vote-dot vote-dot--${item.choice}`} />{choiceLabel(msg, item.choice)}</button>)}
            </div>}
          </div>
          <div className="p6-args-panel">
            <ArgumentSide side="pro" items={card.arguments.for} />
            <ArgumentSide side="con" items={card.arguments.against} />
          </div>
        </div>
        <div className="p6-nav">
          <button type="button" className="p6-navbtn p6-navbtn--prev" disabled={prevPosition === undefined} aria-label={msg('conv-nav-prev-aria')} onClick={() => { if (prevPosition !== undefined) navigate(data.cards[prevPosition]!.featuredStatementId); }}><span className="dir-glyph" aria-hidden="true">←</span> {msg('conv-nav-prev')}</button>
          <span className="p6-nav-counter" aria-live="polite">{msg('conv-of', countOf(index), reachable.length)}</span>
          <button type="button" className="p6-navbtn p6-navbtn--next" disabled={nextPosition === undefined} aria-label={msg('conv-nav-next-aria')} onClick={() => { if (nextPosition !== undefined) navigate(data.cards[nextPosition]!.featuredStatementId); }}>{msg('conv-nav-next')} <span className="dir-glyph" aria-hidden="true">→</span></button>
        </div>
      </div>;
    })}
    {done && !finishing && <Completion workspace={workspace} />}
  </>;
}
