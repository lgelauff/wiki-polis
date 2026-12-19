import {useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent} from 'react';
import {useMutation, useQuery, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';
import {useLocation, useParams} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {
  conversationWorkspaceQuery,
  createStatement,
  exploreStateQuery,
  putExploreVote,
  sessionQuery,
} from '../../api/queries';
import {NavigationRedirect} from './external-redirect';
import {LegacyArgumentMappingPanel} from './argument-mapping-panel';
import {LegacyInformedVotingPanel} from './informed-voting-panel';
import {LegacyPreliminaryResultsPanel} from './preliminary-results-panel';
import {LegacyIntermediateResultsPanel} from './intermediate-results-panel';
import {LegacyShell} from './legacy-shell';
import {CheckStep, FarRewordingQuestion, useStatementChecks} from './statement-check-step';
import {InternalLink} from '../../internal-link';
import {LegacyContentFlag} from './legacy-content-flag';
import {consentRefusalCopy, PracticeConsent, useClearedByConsent} from './practice-consent';
import {AccessLostNotice, accessLostRefusalCopy} from './access-lost';
import {RevealTimeline} from './reveal-timeline';
import {WritingTips} from './writing-tips';
import {useMessage, type Message} from '../../i18n/messages';
import {phaseLabel, statementErrorCopy, tabLabel, workspaceErrorCopy} from '../../i18n/server-labels';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {useDateFormat} from '../../i18n/dates';
import {LoginPrompt} from './login-prompt';
import {isMaintenance, maintenanceCopy} from '../../maintenance';
import {countCharacters, fitsLimit} from '../../text-rules';

type Workspace = components['schemas']['ConversationWorkspace'];
type WorkspaceTab = components['schemas']['ConversationWorkspaceTab']['key'];
type Explore = components['schemas']['ExploreState'];
type VoteChoice = components['schemas']['ExploreVoteRequest']['choice'];
type ComposerMode = 'suggest' | 'new' | null;
/** The most characters a statement may have; the server refuses a longer one. */
const STATEMENT_MAX_CHARACTERS = 280;
type InviteOnlyDetails = {
  title: string;
  slug?: string;
  gatingType?: string | null;
  viewer?: string | null;
  certainty?: string | null;
  reason?: string | null;
  canModerate?: boolean;
  links?: {home?: string; invitations?: string};
};

function requiredSlug(value: string | undefined) {
  if (!value) throw new Error('Missing route parameter: slug');
  return value;
}

function inviteOnlyDetails(error: unknown): InviteOnlyDetails | null {
  if (!(error instanceof ApiContractError)
      || !['access_required', 'invite_only'].includes(error.code)) return null;
  const details = error.details as Partial<InviteOnlyDetails> | undefined;
  if (!details || typeof details.title !== 'string') return null;
  return details as InviteOnlyDetails;
}

/** A voucher-gated consultation refuses in its own words, and a visitor without a
 *  voucher account is pointed at the page where a code is typed (#368). */
function VoucherRefusalPage({details}: {details: InviteOnlyDetails}) {
  const msg = useMessage();
  const title = escapeHtml(details.title);
  const copy = details.reason === 'access-voucher-other'
    ? {heading: msg('forbidden-voucher-other-heading'), body: msg('forbidden-voucher-other-body', title), entry: false}
    : details.reason === 'access-voucher-revoked'
      ? {heading: msg('forbidden-lost-voucher-heading'), body: msg('forbidden-lost-voucher-body', title), entry: false}
      : {heading: msg('forbidden-voucher-heading'), body: msg('forbidden-voucher-body', title), entry: Boolean(details.slug)};
  return (
    <LegacyShell title={msg('forbidden-invite-doc-title')}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <h1 style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{copy.heading}</h1>
        <p
          style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 1.5rem'}}
          dangerouslySetInnerHTML={richHtml(copy.body)}
        />
        {copy.entry && (
          <p style={{margin: '0 0 1.5rem'}}>
            <InternalLink className="btn-primary" href={`/c/${encodeURIComponent(details.slug ?? '')}/v`}>{msg('forbidden-voucher-link')}</InternalLink>
          </p>
        )}
        <InternalLink href={details.links?.home ?? '/'} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>{msg('forbidden-invite-back-home')}</InternalLink>
      </div>
    </LegacyShell>
  );
}

/** A wiki-based consultation (#406 part b) refuses in the general words, never as a
 *  missing invitation. An account nobody has checked yet is sent to the entry page, where
 *  the check runs (this page's read never runs it); when no check can run for the account
 *  the page says so, with no link and no "try again"; then a check that could not decide,
 *  then lost access for someone who took part, then the plain refusal. The rule-by-rule
 *  text is #529. */
function WikiRefusalPage({details}: {details: InviteOnlyDetails}) {
  const msg = useMessage();
  const title = escapeHtml(details.title);
  const entry = details.reason === 'access-not-checked-yet' && Boolean(details.slug);
  const seeWhy = details.reason === 'access-wiki-ineligible' && Boolean(details.slug);
  const copy = entry
    ? {heading: msg('forbidden-unconfirmed-heading'), body: msg('forbidden-unchecked-body', title)}
    : details.reason === 'access-check-not-running'
    ? {heading: msg('forbidden-unconfirmed-heading'), body: msg('forbidden-elig-no-check', title)}
    : details.certainty === 'temporary'
    ? {heading: msg('forbidden-unconfirmed-heading'), body: msg('forbidden-unconfirmed-temporary', title)}
    : details.certainty === 'inconclusive'
      ? {heading: msg('forbidden-unconfirmed-heading'), body: msg('forbidden-unconfirmed-inconclusive', title)}
      : details.viewer === 'access_lost'
        ? {heading: msg('forbidden-lost-heading'), body: msg('forbidden-lost-body', title)}
        : {heading: msg('forbidden-access-heading'), body: msg('forbidden-access-body', title)};
  return (
    <LegacyShell title={msg('forbidden-invite-doc-title')}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <h1 style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{copy.heading}</h1>
        <p
          style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 1.5rem'}}
          dangerouslySetInnerHTML={richHtml(copy.body)}
        />
        {entry && (
          <p style={{margin: '0 0 1.5rem'}}>
            <InternalLink className="btn-primary" href={`/accept/${encodeURIComponent(details.slug ?? '')}`}>{msg('forbidden-unchecked-link')}</InternalLink>
          </p>
        )}
        {/* A refused account reaches the rules it does not meet: the entry page lists them. */}
        {seeWhy && (
          <p style={{margin: '0 0 1.5rem'}}>
            <InternalLink href={`/accept/${encodeURIComponent(details.slug ?? '')}`}>{msg('forbidden-elig-see-why')}</InternalLink>
          </p>
        )}
        <InternalLink href={details.links?.home ?? '/'} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>{msg('forbidden-invite-back-home')}</InternalLink>
      </div>
    </LegacyShell>
  );
}

function InviteOnlyPage({details}: {details: InviteOnlyDetails}) {
  const msg = useMessage();
  if (details.gatingType === 'voucher' || details.reason === 'access-voucher-other') {
    return <VoucherRefusalPage details={details} />;
  }
  if (details.gatingType === 'wiki_based') return <WikiRefusalPage details={details} />;
  return (
    <LegacyShell title={msg('forbidden-invite-doc-title')}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <h1 style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{msg('forbidden-invite-heading')}</h1>
        <p
          style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 1.5rem'}}
          dangerouslySetInnerHTML={richHtml(msg('forbidden-invite-body', escapeHtml(details.title)))}
        />
        {details.canModerate && details.links?.invitations && (
          <div style={{background: '#f0f4ff', border: '1px solid #c7d3f5', borderRadius: 8, padding: '1rem 1.25rem', fontSize: 14, color: 'var(--ink)', lineHeight: 1.6, marginBottom: '1.5rem'}}>
            <strong>{msg('forbidden-invite-mod-lead')}</strong>{' '}
            {msg('forbidden-invite-mod-body')}{' '}
            <InternalLink href={details.links.invitations} style={{color: 'var(--accent)'}}>{msg('forbidden-invite-mod-link')}</InternalLink>
          </div>
        )}
        <InternalLink href={details.links?.home ?? '/'} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>{msg('forbidden-invite-back-home')}</InternalLink>
      </div>
    </LegacyShell>
  );
}

function shortTitle(value: string) {
  return value.length > 40 ? `${value.slice(0, 39)}…` : value;
}

function ConversationCrumb({data}: {data: Workspace}) {
  const msg = useMessage();
  return (
    <nav className="header-crumb" aria-label={msg('conv-crumb-aria')}>
      <span className="header-crumb-sep">/</span>
      <span>{shortTitle(data.title)}</span>
      <InternalLink className="header-manage-link" href={data.links.about}>{msg('conv-crumb-about')}</InternalLink>
      {data.capabilities.moderate && data.links.manage && (
        <InternalLink className="header-manage-link" href={data.links.manage}>{msg('conv-crumb-manage')}</InternalLink>
      )}
    </nav>
  );
}

/** Whether the ballots a participant is about to cast count. Each variant is one whole
 *  sentence per message rather than a shared frame with a swapped word, so no translation
 *  can blur "real" into "demonstration" — the two readings never share a string. */
function SpaceWarning({space}: {space: 'real' | 'demo'}) {
  const msg = useMessage();
  const [visible, setVisible] = useState(true);
  if (!visible) return null;
  const real = space === 'real';
  return (
    <div className={`space-warn space-warn--${space}`} id="space-warn" role={real ? 'alert' : 'status'}>
      <span>
        <strong>{real ? msg('conv-space-warn-live-label') : msg('conv-space-warn-demo-label')}</strong>{' '}
        {real ? msg('conv-space-warn-live-body') : msg('conv-space-warn-demo-body')}{' '}
        <InternalLink href="/demo">{real ? msg('conv-space-warn-live-link') : msg('conv-space-warn-demo-link')}</InternalLink>
      </span>
      <button type="button" className="space-warn-ok" id="space-warn-x" onClick={() => setVisible(false)}>{msg('conv-space-warn-ok')}</button>
    </div>
  );
}

/** How long the vote buttons of a freshly appeared Explore card ignore a pointer click or tap
 *  (#505). Exported so the guard's tests can wait exactly as long as the guard does. */
export const VOTE_INPUT_GUARD_MS = 500;
/** How long they ignore a keyboard activation (Enter/Space): the new card's Agree button has
 *  the focus, so a held or repeated Enter from the Move on button would land on it (#505). */
export const VOTE_KEY_GUARD_MS = 1500;

function VoteChoices({disabled, focus, onVote}: {disabled: boolean; focus: boolean; onVote: (choice: VoteChoice, keyboard: boolean) => void}) {
  const msg = useMessage();
  // A keyboard activation is a click with `detail === 0` that follows an Enter or Space keydown
  // on the same button. Assistive technology also clicks with `detail === 0`, but without a
  // keydown: it gets the pointer window, not the longer key window (p527-03).
  const keyed = useRef<EventTarget | null>(null);
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    keyed.current = event.key === 'Enter' || event.key === ' ' ? event.currentTarget : null;
  };
  const activate = (choice: VoteChoice) => (event: MouseEvent<HTMLButtonElement>) => {
    const keyboard = event.detail === 0 && keyed.current === event.currentTarget;
    keyed.current = null;
    onVote(choice, keyboard);
  };
  return (
    <div className="vote-choice-row" id="vote-choice-row">
      <button type="button" className="vote-choice" data-type="agree" disabled={disabled} onKeyDown={onKeyDown} onClick={activate('agree')} autoFocus={focus}><span className="vote-dot vote-dot--agree" />{msg('conv-vote-agree')}</button>
      <button type="button" className="vote-choice" data-type="neutral" disabled={disabled} onKeyDown={onKeyDown} onClick={activate('pass')}><span className="vote-dot vote-dot--pass" />{msg('conv-vote-pass')}</button>
      <button type="button" className="vote-choice" data-type="disagree" disabled={disabled} onKeyDown={onKeyDown} onClick={activate('disagree')}><span className="vote-dot vote-dot--disagree" />{msg('conv-vote-disagree')}</button>
    </div>
  );
}

function Progress({progress, help}: {
  progress: Explore['progress'];
  /** The `?` that replays the walkthrough's bubbles (#503), once the row is there. */
  help?: {pressed: boolean; onPress: () => void} | null;
}) {
  const msg = useMessage();
  const completed = progress.completed;
  const remaining = progress.remaining;
  return (
    <div className="vote-progress-row" id="vote-progress-row">
      <span className="vote-progress-count"><span id="votes-done" className="vote-progress-voted">{completed}</span><span className="vote-progress-sep"> / </span><span id="votes-total">{progress.total}</span>{' '}<span className="vote-progress-label">{msg('conv-vote-voted-label')}</span></span>
      <div className="vote-progress-bar-wrap">
        <div className="vote-progress-bar" id="vote-progress-bar" role="progressbar" aria-label={msg('conv-vote-progress-aria')} aria-valuemin={0} aria-valuenow={completed} aria-valuemax={progress.total} aria-valuetext={msg('conv-vote-progress-valuetext', completed, progress.total)}>
          {Array.from({length: completed}, (_, index) => <div className="vote-seg vote-seg--done" key={`done-${index}`} />)}
          {remaining > 0 && <div className="vote-seg vote-seg--current" />}
          {Array.from({length: Math.max(0, remaining - 1)}, (_, index) => <div className="vote-seg vote-seg--queued" key={`queued-${index}`} />)}
        </div>
      </div>
      <span className="vote-progress-queued" id="vote-progress-queued" />
      {help && <button type="button" className="walk-help" id="walk-help" aria-label={msg('conv-triad-help')} title={msg('conv-triad-help')} aria-expanded={help.pressed} aria-controls={help.pressed ? 'walk-tip' : undefined} onClick={help.onPress}>?</button>}
    </div>
  );
}

function Composer({mode, data, newStatementUnlocked, slug, csrfToken, onCancel, onSubmitted}: {
  mode: Exclude<ComposerMode, null>;
  data: Explore;
  /** Whether the New statement card is unlocked, by the page's own count of responses:
   *  the vote that unlocks it is not yet in `data` (#469). */
  newStatementUnlocked: boolean;
  slug: string;
  csrfToken: string;
  onCancel: () => void;
  onSubmitted: () => void;
}) {
  const original = mode === 'suggest' ? data.currentStatement?.text ?? '' : '';
  const [text, setText] = useState(original);
  const [idempotencyKey] = useState(() => globalThis.crypto.randomUUID());
  const queryClient = useQueryClient();
  // Two-step submit (#559 part a): Submit runs the checks first. Nothing noticed: the
  // statement goes straight in. Something noticed: the step shows, with its own Submit.
  const checks = useStatementChecks(slug, csrfToken, data.statementChecks,
    mode === 'suggest' ? data.currentStatement?.id ?? null : null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // How the draft goes in: as typed (a rewording or a new statement), as a far rewording
  // the participant confirmed, or as a new statement instead of the rewording (#469).
  const mutation = useMutation({
    mutationFn: (how: 'as-typed' | 'confirmed' | 'as-new' = 'as-typed') => createStatement(slug, {
      text: text.trim(),
      ...(mode === 'suggest' && data.currentStatement && how !== 'as-new'
        ? {derivedFromStatementId: data.currentStatement.id}
        : {}),
      ...(how === 'confirmed' ? {confirmedRewording: true} : {}),
    }, csrfToken, how === 'as-new' ? `${idempotencyKey}-new` : idempotencyKey),
    onSuccess: onSubmitted,
    // A refusal closes the step, so the text can be edited again next to the error. An
    // unknown outcome keeps it: Submit then retries the same attempt. A far rewording keeps
    // it too: its question takes the step's place (#469).
    onError: (failure) => {
      if (failure instanceof ApiContractError
        && (failure.code === 'command_outcome_unknown' || failure.code === 'idempotency_conflict'
          || failure.code === 'derivative_similarity_too_low')) return;
      // Closed while the composer was open (#304 part a): reload the explore state so the New
      // statement card locks behind it. The typed text and the refusal stay as they are.
      if (failure instanceof ApiContractError && failure.code === 'new_statements_closed') {
        void queryClient.invalidateQueries({queryKey: exploreStateQuery(slug).queryKey});
      }
      checks.reset();
      textareaRef.current?.focus();
    },
  });
  useClearedByConsent(mutation.error, mutation.reset);
  // After an unknown outcome the text stays as it was, and Submit retries the same attempt
  // without checking again, so the same statement is not sent twice.
  const unknownOutcome = mutation.error instanceof ApiContractError
    && (mutation.error.code === 'command_outcome_unknown' || mutation.error.code === 'idempotency_conflict');
  async function submit() {
    if (unknownOutcome) { mutation.mutate('as-typed'); return; }
    const findings = await checks.run(text);
    if (findings !== null && findings.length === 0) mutation.mutate('as-typed');
  }
  const msg = useMessage();
  const suggest = mode === 'suggest';
  const title = suggest ? msg('conv-triad-suggest-title') : msg('conv-triad-newstmt-title');
  const helperId = suggest ? 'composer-suggest-helper' : 'composer-newstmt-helper';
  const errorId = suggest ? 'composer-suggest-error' : 'composer-newstmt-error';
  // Only a rejection of the text itself marks the field invalid: a rewording that strayed
  // too far, or a text identical to an existing statement. The other failures say nothing
  // about what was typed.
  // A rewording far from its original is a question, not an error (#469).
  const farRewording = mutation.error instanceof ApiContractError
    && mutation.error.code === 'derivative_similarity_too_low';
  const textRejected = mutation.error instanceof ApiContractError
    && mutation.error.code === 'statement_exists';
  // Text over the limit is kept as typed, never cut (#558): the counter says how much to
  // remove and Submit waits until it fits. The server's 1–280 check stays the backstop.
  const countId = suggest ? 'composer-suggest-count' : 'composer-newstmt-count';
  const characters = countCharacters(text);
  const overLimit = Math.max(0, characters - STATEMENT_MAX_CHARACTERS);
  // Within 280 but over the hidden storage caps (long emoji sequences): the server refuses it.
  const fits = fitsLimit(text, STATEMENT_MAX_CHARACTERS);
  const tooBig = !fits && overLimit === 0 && characters > 0;
  // While the Check step (or the far-rewording question) shows, the box is read-only and
  // points at it, which says why.
  const stepId = suggest ? 'composer-suggest-step' : 'composer-newstmt-step';
  const describedBy = [helperId, (overLimit > 0 || tooBig) && countId, checks.step !== null && stepId, mutation.error && !farRewording && errorId].filter(Boolean).join(' ');
  return (
    <div id={suggest ? 'composer-suggest' : 'composer-newstmt'} className="v2-composer">
      <div className="v2-composer-header">
        <div>
          <div className="v2-composer-title" id={suggest ? 'composer-suggest-title' : 'composer-newstmt-title'}>{title}</div>
          <div className="v2-composer-helper" id={helperId}>{suggest ? msg('conv-suggest-helper') : msg('conv-newstmt-helper')}{' '}<InternalLink href="/help/statements" target="_blank" rel="noopener">{msg('conv-writing-tips')}<span className="sr-only">{' '}{msg('common-opens-in-new-tab')}</span></InternalLink></div>
          {/* How many new statements are left shows where it matters: here, and in the
              walkthrough's Propose bubble, not on the row (#503, BB-3). */}
          {!suggest && <div className="v2-composer-quota">{msg('conv-newstmt-remaining', data.newStatement.remaining, data.newStatement.quota)}</div>}
        </div>
        <span className="propose-charcount" id={countId}>{overLimit > 0 ? msg('conv-composer-over-limit', overLimit) : tooBig ? msg('conv-composer-too-big') : msg('conv-composer-charcount', characters)}</span>
      </div>
      <WritingTips text={text} />
      <textarea ref={textareaRef} readOnly={checks.step !== null || checks.running || mutation.isPending || unknownOutcome || farRewording} className="v2-composer-textarea" aria-labelledby={suggest ? 'composer-suggest-title' : 'composer-newstmt-title'} aria-describedby={describedBy} aria-invalid={textRejected || overLimit > 0 || tooBig || undefined} placeholder={suggest ? msg('conv-suggest-placeholder') : msg('conv-newstmt-placeholder')} value={text} onChange={(event) => setText(event.target.value)} onFocus={(event) => { if (suggest) event.currentTarget.select(); }} autoFocus />
      <div className="v2-composer-footer">
        <span className="v2-composer-hint">{suggest ? msg('conv-suggest-hint') : msg('conv-newstmt-hint')}</span>
        <div className="v2-composer-btns">
          <button type="button" className="btn-small btn-muted" onClick={onCancel}>{msg('common-cancel')}</button>
          {checks.step === null && !farRewording && <button type="button" className="propose-submit-btn" disabled={checks.running || mutation.isPending || !fits || (suggest && text.trim() === original.trim())} onClick={() => { void submit(); }}>{checks.running ? msg('conv-check-running') : msg('conv-composer-submit-first')}</button>}
          {/* The button's own text changes too; this says it to a screen reader. */}
          <span className="sr-only" role="status">{checks.running ? msg('conv-check-running') : ''}</span>
        </div>
      </div>
      {checks.step !== null && !farRewording && (
        <CheckStep id={stepId} findings={checks.step} submitting={mutation.isPending}
          onUse={(suggestion) => { setText(suggestion); mutation.reset(); checks.reset(); textareaRef.current?.focus(); }}
          onEdit={() => { mutation.reset(); checks.reset(); textareaRef.current?.focus(); }}
          onSubmit={() => mutation.mutate('as-typed')} />
      )}
      {farRewording && (
        <FarRewordingQuestion id={stepId} submitting={mutation.isPending}
          canSubmitAsNew={newStatementUnlocked && data.newStatement.remaining > 0}
          onConfirm={() => mutation.mutate('confirmed')}
          onSubmitAsNew={() => mutation.mutate('as-new')}
          onEdit={() => { mutation.reset(); checks.reset(); textareaRef.current?.focus(); }} />
      )}
      {mutation.error && !farRewording && <p className="error" id={errorId} role="alert">{accessLostRefusalCopy(msg, mutation.error) ?? statementErrorCopy(msg, mutation.error)}</p>}
    </div>
  );
}

/** The walkthrough's bubbles, one per option in the row after a vote (#503). */
type TipKey = 'next' | 'suggest' | 'propose';
const TIP_ORDER: TipKey[] = ['next', 'suggest', 'propose'];
/** Which bubbles this browser has seen, and whether automatic bubbles are off. Only in this
 *  browser: nothing about it reaches the server. */
const WALK_STORAGE_KEY = 'wp-walk-v1';
type Walk = {seen: TipKey[]; off: boolean};

function readWalk(): Walk {
  try {
    const stored: unknown = JSON.parse(globalThis.localStorage.getItem(WALK_STORAGE_KEY) ?? 'null');
    const value = (stored ?? {}) as Partial<Walk>;
    return {
      seen: Array.isArray(value.seen) ? TIP_ORDER.filter((key) => value.seen!.includes(key)) : [],
      off: value.off === true,
    };
  } catch {
    return {seen: [], off: false};
  }
}

function writeWalk(walk: Walk) {
  try {
    globalThis.localStorage.setItem(WALK_STORAGE_KEY, JSON.stringify(walk));
  } catch {
    // Storage refused (a private window, a full quota): the bubbles show again next time.
  }
}

function markSeen(key: TipKey) {
  const walk = readWalk();
  if (!walk.seen.includes(key)) writeWalk({...walk, seen: [...walk.seen, key]});
}

type ShownTip = {key: TipKey; replay: TipKey[] | null};

function WalkTip({tip, quota, quotaRemaining, onClose, onNext, onOff}: {
  tip: ShownTip;
  quota: number;
  quotaRemaining: number;
  onClose: () => void;
  onNext: () => void;
  onOff: () => void;
}) {
  const msg = useMessage();
  const ref = useRef<HTMLDivElement>(null);
  // The caret points at the middle of the button the bubble is about.
  useLayoutEffect(() => {
    const bubble = ref.current;
    const button = document.getElementById(`triad-${tip.key === 'propose' ? 'newstmt' : tip.key}`);
    if (!bubble || !button) return;
    const centre = button.getBoundingClientRect().left + button.getBoundingClientRect().width / 2;
    bubble.style.setProperty('--walk-caret-x', `${centre - bubble.getBoundingClientRect().left}px`);
  }, [tip.key]);
  const [title, body] = tip.key === 'next'
    ? [msg('conv-triad-next-title'), msg('conv-triad-next-sub')]
    : tip.key === 'suggest'
      ? [msg('conv-triad-suggest-title'), msg('conv-triad-suggest-sub')]
      : [msg('conv-triad-newstmt-title'), msg('conv-newstmt-helper')];
  const replayNext = tip.replay ? tip.replay[tip.replay.indexOf(tip.key) + 1] : undefined;
  return (
    <div className="walk-tip" id="walk-tip" ref={ref} role="note" data-for={tip.key}>
      <span className="walk-tip-title">{title}</span>
      <span className="walk-tip-body">{body}</span>
      {tip.key === 'propose' && <span className="walk-tip-quota">{msg('conv-newstmt-remaining', quotaRemaining, quota)}</span>}
      <button type="button" className="walk-tip-close" aria-label={msg('base-dismiss')} onClick={onClose}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
      {tip.replay === null
        ? <div className="walk-tip-controls"><button type="button" className="walk-tip-off" onClick={onOff}>{msg('conv-walk-off')}</button></div>
        : replayNext && <div className="walk-tip-controls"><button type="button" className="walk-tip-next" onClick={onNext}>{msg('conv-walk-next')} <span className="dir-glyph" aria-hidden="true">→</span></button></div>}
    </div>
  );
}

/** The row under the card after a vote (#503): Reword | Next statement | Propose, with the
 *  middle one filled and focused. Before the first vote there is no row. When every
 *  statement is answered, only Propose is left. Short labels; the full name of a side
 *  option is its description, and a bubble explains the rest. */
function NextStepRow({allDone, thresholdUnlocked, closed, quotaRemaining, votesUntilUnlock, canSuggest, tipFor, onSuggest, onNext, onNew}: {
  allDone: boolean;
  thresholdUnlocked: boolean;
  /** The organizer closed new statements by hand (#304 part a); rewording stays open. */
  closed: boolean;
  quotaRemaining: number;
  votesUntilUnlock: number;
  /** False for a meta statement: it is the organizer's wording and cannot be reworded (#415). */
  canSuggest: boolean;
  /** The option a bubble is showing for, which it describes and lights. */
  tipFor: TipKey | null;
  onSuggest: () => void;
  onNext: () => void;
  onNew: () => void;
}) {
  const msg = useMessage();
  const newStatementUnlocked = !closed && thresholdUnlocked && quotaRemaining > 0;
  // Until Propose can be used, its place says why, as text (BB-2): no button that does nothing.
  const availability = closed
    ? msg('conv-newstmt-closed')
    : !thresholdUnlocked
      ? msg('conv-newstmt-unlocks-more', votesUntilUnlock)
      : msg('conv-newstmt-limit-reached');
  const describedBy = (key: TipKey, own?: string) => [own, tipFor === key && 'walk-tip'].filter(Boolean).join(' ') || undefined;
  const lit = (key: TipKey) => (tipFor === key ? ' v2-next-btn--lit' : '');
  const showSuggest = canSuggest && !allDone;
  return (
    <div className={`v2-triad${allDone ? ' v2-triad--alldone' : ''}`} id="v2-triad">
      <div className="v2-triad-label" id="v2-triad-label" aria-live="polite">{allDone ? msg('conv-triad-alldone-label') : msg('conv-triad-active-label')}</div>
      <div className={`v2-next-row${allDone ? ' v2-next-row--one' : showSuggest ? '' : ' v2-next-row--two'}`} role="group" aria-labelledby="v2-triad-label">
        {showSuggest && <button type="button" className={`v2-next-btn${lit('suggest')}`} id="triad-suggest" aria-describedby={describedBy('suggest', 'triad-suggest-long')} onClick={onSuggest}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8" /><path d="M14 7h7v7" /></svg>
          <span>{msg('conv-triad-suggest-short')}</span>
        </button>}
        {!allDone && <button type="button" className={`v2-next-btn v2-next-btn--primary${lit('next')}`} id="triad-next" aria-describedby={describedBy('next')} onClick={onNext}>
          <span>{msg('conv-triad-next-title')}</span>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14" /><path d="M13 5l7 7-7 7" /></svg>
        </button>}
        {newStatementUnlocked
          ? <button type="button" className={`v2-next-btn${lit('propose')}`} id="triad-newstmt" aria-describedby={describedBy('propose', 'triad-newstmt-long')} onClick={onNew}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
            <span>{msg('conv-triad-newstmt-short')}</span>
          </button>
          : <p className="v2-next-locked" id="triad-newstmt-locked">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
            <span className="sr-only">{msg('conv-triad-newstmt-title')}</span> <span>{availability}</span>
          </p>}
      </div>
      {/* The full names of the short side buttons: their descriptions, read with them. */}
      <span hidden id="triad-suggest-long">{msg('conv-triad-suggest-title')}</span>
      <span hidden id="triad-newstmt-long">{msg('conv-triad-newstmt-title')}</span>
    </div>
  );
}

function ExplorePanel({slug, csrfToken, accessLost}: {slug: string; csrfToken: string; accessLost: boolean}) {
  const msg = useMessage();
  const {data, refetch} = useSuspenseQuery(exploreStateQuery(slug));
  const [storedReceipt, setReceipt] = useState<components['schemas']['ExploreVoteReceipt'] | null>(null);
  const [recordedVoteFor, setRecordedVoteFor] = useState<number | null>(null);
  const [composer, setComposer] = useState<ComposerMode>(null);
  const [submitted, setSubmitted] = useState(false);
  const [tip, setTip] = useState<ShownTip | null>(null);
  // The card an automatic bubble was decided for: one decision per card, so "change" and a
  // second response on the same card bring no new bubble.
  const tipDecidedFor = useRef<number | null>(null);
  const [loadingNext, setLoadingNext] = useState(false);
  // The error behind a failed reload of the next card, or null; false while none failed.
  const [nextFailed, setNextFailed] = useState<unknown>(false);
  const nextPending = useRef(false);
  const statementId = data.currentStatement?.id ?? null;
  // A receipt belongs to the card it was given for: the next card never shows it, even in the
  // render before Move on has finished.
  const receipt = storedReceipt && storedReceipt.statementId === statementId ? storedReceipt : null;
  // #505: a double click, or a held Enter, on Move on must not answer a card unread.
  // - While the next card loads, the old card keeps its receipt (no vote buttons), and Move on
  //   does nothing more. From the moment Move on is pressed until the next card is on screen,
  //   no vote counts either: "change" on the old card must not take a second vote.
  // - A card that replaced another one then ignores a pointer click for VOTE_INPUT_GUARD_MS
  //   and a keyboard activation for VOTE_KEY_GUARD_MS.
  // Silently: the buttons keep their look and tab stop (a disabled flash on every card reads
  // as a broken control). The first card after page load is not guarded, nor are the buttons
  // that "change" brings back after a vote. Refs, set in a layout effect, so the guard is in
  // place before the new card can receive any input; a monotonic clock, so no timer is left
  // running and a change of the system time cannot open or close the window.
  const seenStatement = useRef(statementId);
  const voteGuard = useRef<{shownAt: number | null; awaitingNext: boolean}>({shownAt: null, awaitingNext: false});
  const vote = useMutation({
    mutationFn: (choice: VoteChoice) => {
      if (!data.currentStatement) throw new Error('There is no statement to vote on.');
      return putExploreVote(slug, data.currentStatement.id, {choice}, csrfToken);
    },
    onSuccess: (nextReceipt) => {
      voteGuard.current.shownAt = null;
      setReceipt(nextReceipt);
      setRecordedVoteFor(nextReceipt.statementId);
    },
  });
  useClearedByConsent(vote.error, vote.reset);
  useLayoutEffect(() => {
    if (seenStatement.current === statementId) return;
    seenStatement.current = statementId;
    voteGuard.current = {shownAt: statementId === null ? null : performance.now(), awaitingNext: false};
  }, [statementId]);
  function castVote(choice: VoteChoice, keyboard: boolean) {
    const guard = voteGuard.current;
    if (statementId === null || guard.awaitingNext) return;
    if (guard.shownAt !== null
      && performance.now() - guard.shownAt < (keyboard ? VOTE_KEY_GUARD_MS : VOTE_INPUT_GUARD_MS)) return;
    vote.mutate(choice);
  }
  async function next() {
    if (nextPending.current) return;
    nextPending.current = true;
    const shown = seenStatement.current;
    voteGuard.current.awaitingNext = true;
    setLoadingNext(true);
    setNextFailed(false);
    const result = await refetch();
    // A new card lifts the block itself, when it is committed. The same card back (or a failed
    // reload) never will, so lift it here.
    if (result.isError || (result.data?.currentStatement?.id ?? null) === shown) {
      voteGuard.current.awaitingNext = false;
    }
    nextPending.current = false;
    setLoadingNext(false);
    if (result.isError) {
      // The old card keeps its receipt, so Move on is right there to try again.
      setNextFailed(result.error ?? true);
      return;
    }
    setReceipt(null);
    setComposer(null);
    setSubmitted(false);
    setRecordedVoteFor(null);
  }
  const allDone = data.progress.allDone && receipt === null;
  const completed = Math.min(
    data.progress.total,
    data.progress.completed + (recordedVoteFor !== null && recordedVoteFor === statementId ? 1 : 0),
  );
  const progress = {
    ...data.progress,
    completed,
    remaining: Math.max(0, data.progress.total - completed),
    allDone: completed >= data.progress.total,
  };
  const thresholdUnlocked = progress.allDone
    || completed >= data.newStatement.unlockAfter;
  const votesUntilUnlock = Math.max(
    0, data.newStatement.unlockAfter - completed,
  );
  const newStatementUsable = !data.newStatement.closed && thresholdUnlocked && data.newStatement.remaining > 0;
  const canSuggest = data.capabilities.suggestWording;
  // Next statement takes the focus after a response, so Enter goes on (#503).
  useEffect(() => {
    if (!receipt || composer || submitted) return;
    document.getElementById('triad-next')?.focus();
  }, [composer, receipt, submitted]);
  // The walkthrough (#503): at most one bubble per response, each the first time its option
  // can be used. Propose first on the response that unlocks it, then Next statement, then
  // Reword on a later card. Shown once, then never again by itself.
  const receiptFor = receipt?.statementId ?? null;
  useEffect(() => {
    if (receiptFor === null || tipDecidedFor.current === receiptFor) return;
    tipDecidedFor.current = receiptFor;
    const walk = readWalk();
    if (walk.off) return;
    const due = TIP_ORDER.filter((key) => !walk.seen.includes(key)
      && (key !== 'propose' || newStatementUsable) && (key !== 'suggest' || canSuggest));
    const key = due.includes('propose') ? 'propose' : due[0];
    if (!key) return;
    markSeen(key);
    setTip({key, replay: null});
  }, [receiptFor, newStatementUsable, canSuggest]);
  // Esc closes a bubble, wherever the focus is.
  useEffect(() => {
    if (!tip) return;
    const onKey = (event: globalThis.KeyboardEvent) => { if (event.key === 'Escape') setTip(null); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [tip]);
  const rowShown = !composer && !submitted && (receipt !== null || allDone);
  // What `?` replays: the options that can be used now, in the walkthrough's order.
  const replayable = TIP_ORDER.filter((key) => key === 'propose'
    ? newStatementUsable
    : !allDone && (key === 'next' || canSuggest));
  function replay() {
    if (tip?.replay) { setTip(null); return; }
    if (replayable[0]) setTip({key: replayable[0], replay: replayable});
  }
  // Any button in the row closes the bubble; using an option means its bubble is not needed.
  const choose = (key: TipKey, action: () => void) => () => {
    setTip(null);
    markSeen(key);
    action();
  };
  return (
    <div className="voting-col">
      <div id="particiapi-client" aria-busy={loadingNext}>
        <Progress progress={progress} help={rowShown && replayable.length > 0 ? {pressed: tip?.replay != null, onPress: replay} : null} />
        <p className="sr-only" id="statement-live" role="status" aria-live="polite">{data.currentStatement?.text}</p>
        {!allDone && data.currentStatement && (
          <div className="statement-card" id="statement-card">
            <LegacyContentFlag slug={slug} target={{contentType: 'statement', targetId: data.currentStatement.id}} csrfToken={csrfToken} corner />
            <div className="statement-card-header">
              <span className="stmt-meta-left"><span className="stmt-dot" /><span className="stmt-meta-label">{data.currentStatement.isMeta ? msg('meta-statement-label') : msg('conv-vote-statement-label')}</span></span>
              <span className="stmt-meta-right" id="stmt-right-label">{msg('conv-vote-private')}</span>
            </div>
            {data.currentStatement.isMeta && <p id="statement-meta-prompt" className="statement-meta-prompt">{msg('conv-vote-meta-prompt')}</p>}
            <p id="statement-text" className="statement-text">{data.currentStatement.text}</p>
            {/* The response takes the vote buttons' place (#503), which keep their height
                under it, unseen and unreachable: the row below never lands where a vote
                button was, so a double click cannot go on by accident (#505). */}
            <div className={`vote-band${receipt ? ' vote-band--voted' : ''}`}>
              {receipt
                ? <div className="vote-band-buttons" aria-hidden="true" inert><VoteChoices disabled focus={false} onVote={() => undefined} /></div>
                : <VoteChoices disabled={vote.isPending} focus={!accessLost} onVote={castVote} />}
              {receipt && (
                <p className="voted-badge" data-type={receipt.choice === 'pass' ? 'neutral' : receipt.choice}>
                  <span className="voted-badge-check"><svg width="7" height="7" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M2 6.5L4.8 9L10 3.5" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg></span> <span id="voted-label">{msg('conv-vote-you-voted', receipt.choice === 'agree' ? msg('conv-vote-agree') : receipt.choice === 'disagree' ? msg('conv-vote-disagree') : msg('conv-vote-pass'))}</span>
                  <button type="button" className="change-vote-btn" onClick={() => setReceipt(null)}>{msg('conv-vote-change')}</button>
                </p>
              )}
            </div>
          </div>
        )}

        {rowShown && <>
          <NextStepRow allDone={allDone} thresholdUnlocked={thresholdUnlocked} closed={data.newStatement.closed} quotaRemaining={data.newStatement.remaining} votesUntilUnlock={votesUntilUnlock} canSuggest={canSuggest} tipFor={tip?.key ?? null} onSuggest={choose('suggest', () => setComposer('suggest'))} onNext={choose('next', () => void next())} onNew={choose('propose', () => setComposer('new'))} />
          {tip && <WalkTip tip={tip} quota={data.newStatement.quota} quotaRemaining={data.newStatement.remaining} onClose={() => setTip(null)} onNext={() => setTip({key: tip.replay![tip.replay!.indexOf(tip.key) + 1]!, replay: tip.replay})} onOff={() => { writeWalk({...readWalk(), off: true}); setTip(null); }} />}
        </>}
        {composer && <Composer mode={composer} data={data} newStatementUnlocked={!data.newStatement.closed && (thresholdUnlocked || data.newStatement.unlocked)} slug={slug} csrfToken={csrfToken} onCancel={() => setComposer(null)} onSubmitted={() => { setComposer(null); setSubmitted(true); }} />}
        {submitted && (
          <div id="propose-submitted" className="propose-submitted" role="status">
            <span className="check-pill">✓</span><span className="propose-submitted-label">{msg('conv-proposed')}</span>
            <button type="button" className="propose-next-btn" onClick={next}>{msg('conv-propose-next')} <span className="dir-glyph" aria-hidden="true">→</span></button>
          </div>
        )}
        {allDone && (
          <div id="all-done-msg" className="all-done-msg">
            <p className="all-done-label">{data.progress.total === 0 ? msg('conv-nostatements-label') : msg('conv-alldone-label')}</p>
            {data.newStatement.unlocked && <p className="all-done-sub">{msg('conv-alldone-sub')}</p>}
          </div>
        )}
        {vote.error && <div id="conv-error" role="alert"><p className="muted">{accessLostRefusalCopy(msg, vote.error) ?? consentRefusalCopy(msg, vote.error) ?? maintenanceCopy(msg, vote.error) ?? msg('conv-err-submit-vote')}</p></div>}
        {nextFailed !== false && <div id="conv-next-error" role="alert"><p className="muted">{maintenanceCopy(msg, nextFailed) ?? msg('conv-unavailable-body')}</p></div>}
      </div>
    </div>
  );
}

function ClosedWorkspace({data}: {data: Workspace}) {
  const dates = useDateFormat();
  const msg = useMessage();
  const reveal = data.reveal;
  const queryClient = useQueryClient();
  const refreshWorkspace = () => void queryClient.invalidateQueries({queryKey: conversationWorkspaceQuery(data.slug).queryKey});
  const pseudonym = escapeHtml(data.viewer.pseudonym ?? '');
  return (
    <div className="landing-section">
      {reveal ? (
        <>
          <p className="muted" dangerouslySetInnerHTML={richHtml(msg('conv-closed-on', escapeHtml(dates.date(reveal.closedAt))))} />
          <RevealTimeline state={reveal.state} closedAt={reveal.closedAt} opensAt={reveal.opensAt} closesAt={reveal.closesAt} cooldownDays={reveal.cooldownDays} windowDays={reveal.windowDays} countdownTargetAt={reveal.countdownTargetAt} onBoundary={refreshWorkspace} />
          {reveal.state === 'revealed' && <p className="muted" style={{marginTop: '.5rem', fontSize: 13}} dangerouslySetInnerHTML={richHtml(msg('conv-revealed-text', pseudonym))} />}
          {reveal.state === 'open' && <div className="reveal-callout"><p className="reveal-callout-text" dangerouslySetInnerHTML={richHtml(msg('reveal-callout-open-text', pseudonym))} /><InternalLink className="reveal-callout-link" href={`/c/${data.slug}/reveal`}>{msg('reveal-callout-link')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></div>}
          {reveal.state === 'pending' && <p className="muted" style={{marginTop: '.5rem', fontSize: 13}}>{msg('conv-reveal-pending-opens', dates.date(reveal.opensAt))}</p>}
          {reveal.state === 'expired' && <p className="muted" style={{marginTop: '.5rem', fontSize: 13}}>{msg('conv-reveal-expired')}</p>}
        </>
      ) : <p className="muted">{msg('conv-closed-simple')}</p>}
      {data.links.results && <p style={{marginTop: '1rem', fontSize: 14}}><InternalLink href={`/c/${data.slug}/report`}>{msg('conv-read-report')} <span className="dir-glyph" aria-hidden="true">→</span></InternalLink></p>}
    </div>
  );
}

/** The scheduled-transition sentence carries a <time> element whose attributes cannot come
 *  from a translated string. It is built here and passed in as one parameter, so the
 *  sentence itself stays a plain "Next: $1 on $2." frame. */
function scheduledTime(msg: Message, dateTime: (value: string) => string, at: string) {
  return `<time datetime="${escapeHtml(at)}" title="${escapeHtml(msg('conv-scheduled-tz-title'))}">${escapeHtml(dateTime(at))}</time>`;
}

function WorkspaceBody({data, csrfToken, routeTab}: {data: Workspace; csrfToken: string; routeTab: WorkspaceTab | undefined}) {
  const msg = useMessage();
  const dates = useDateFormat();
  const hashTab = useLocation().hash.replace(/^#tab-/, '') as WorkspaceTab;
  const requestedTab = routeTab ?? hashTab;
  const [selectedTab, setActiveTab] = useState<WorkspaceTab>(requestedTab);
  const activeTab = data.tabs.some((tab) => tab.key === selectedTab) ? selectedTab : data.defaultTab;
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    const index = data.tabs.findIndex((tab) => tab.key === activeTab);
    let next = index;
    if (event.key === 'ArrowRight') next = (index + 1) % data.tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + data.tabs.length) % data.tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = data.tabs.length - 1;
    else return;
    event.preventDefault();
    const target = data.tabs[next];
    if (!target) return;
    setActiveTab(target.key);
    tabRefs.current[next]?.focus();
  }

  return (
    <div className="container">
      <h1 className="sr-only">{data.title}</h1>
      {data.accessLost && <AccessLostNotice accessLost={data.accessLost} title={data.title} />}
      {data.spaceWarning && <SpaceWarning space={data.spaceWarning} />}
      {data.space === 'demo' && <div className="mode-lock mode-lock--demo mode-lock--banner" style={{marginBottom: '1rem'}}><span className="mode-lock-dot" aria-hidden="true" />{msg('conv-demo-mode-lock')}</div>}
      {data.descriptionHtml && <div className="intro-text" dangerouslySetInnerHTML={{__html: data.descriptionHtml}} />}
      {data.scheduledTransition && <div className="landing-section output-context"><p className="muted" style={{margin: 0}} dangerouslySetInnerHTML={richHtml(msg('conv-scheduled-transition', escapeHtml(phaseLabel(msg, data.scheduledTransition.target, data.scheduledTransition.targetLabel)), scheduledTime(msg, dates.dateTime, data.scheduledTransition.at)))} /></div>}
      {data.status === 'closed' && <ClosedWorkspace data={data} />}
      {data.status === 'paused' && <div className="landing-section"><p className="muted">{msg('conv-paused')}</p></div>}
      {data.status === 'open' && data.tabs.length === 0 && <div className="landing-section"><p className="muted">{data.cleanup ? msg('conv-cleanup') : msg('conv-nothing-available')}</p></div>}
      {data.tabs.length > 0 && (
        <>
          {data.practiceConsent && <PracticeConsent slug={data.slug} prompt={data.practiceConsent} csrfToken={csrfToken} />}
          {data.tabs.length > 1 && <div className="tab-bar" role="tablist" onKeyDown={keyDown}>{data.tabs.map((tab, index) => <button key={tab.key} ref={(element) => { tabRefs.current[index] = element; }} id={`tab-btn-${tab.key}`} className={`tab-btn${activeTab === tab.key ? ' tab-btn--active' : ''}`} role="tab" data-tab={`tab-${tab.key}`} aria-controls={`tab-${tab.key}`} aria-selected={activeTab === tab.key} tabIndex={activeTab === tab.key ? 0 : -1} onClick={() => setActiveTab(tab.key)}>{tabLabel(msg, tab.key, tab.label)}</button>)}</div>}
          {data.tabs.map((tab) => <div key={tab.key} id={`tab-${tab.key}`} className={`tab-panel${tab.key === 'arguments' ? ' arguments-tab' : ''}${activeTab === tab.key ? ' tab-panel--active' : ' tab-panel--hidden'}`} role="tabpanel" aria-labelledby={`tab-btn-${tab.key}`}>{activeTab === tab.key && (tab.key === 'vote' ? <ExplorePanel slug={data.slug} csrfToken={csrfToken} accessLost={Boolean(data.accessLost)} /> : tab.key === 'results' ? <LegacyIntermediateResultsPanel slug={data.slug} /> : tab.key === 'arguments' ? <LegacyArgumentMappingPanel slug={data.slug} csrfToken={csrfToken} /> : tab.key === 'informed-voting' ? <LegacyInformedVotingPanel workspace={data} csrfToken={csrfToken} /> : tab.key === 'p6-results' ? <LegacyPreliminaryResultsPanel slug={data.slug} /> : <div className="landing-section"><p className="muted">{tabLabel(msg, tab.key, tab.label)}</p></div>)}</div>)}
        </>
      )}
      {data.outroHtml && <div className="outro-text" dangerouslySetInnerHTML={{__html: data.outroHtml}} />}
    </div>
  );
}

export function ConversationWorkspacePage({initialTab}: {initialTab?: WorkspaceTab} = {}) {
  const msg = useMessage();
  const slug = requiredSlug(useParams().slug);
  const location = useLocation();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const workspace = useQuery(conversationWorkspaceQuery(slug));
  useEffect(() => {
    if (workspace.data?.space !== 'demo') return;
    const meta = document.createElement('meta');
    meta.name = 'robots';
    meta.content = 'noindex,nofollow';
    document.head.appendChild(meta);
    return () => meta.remove();
  }, [workspace.data?.space]);
  if (workspace.isPending) return <p className="loading-state" role="status">{msg('common-loading')}</p>;
  if (workspace.error instanceof ApiContractError && workspace.error.code === 'unauthorized') {
    return <LoginPrompt />;
  }
  const restricted = inviteOnlyDetails(workspace.error);
  if (restricted) return <InviteOnlyPage details={restricted} />;
  if (workspace.error) {
    return <LegacyShell title={msg('conv-unavailable-doc-title')}><div className="container"><div className="landing-section"><h1>{workspace.error instanceof ApiContractError && workspace.error.code === 'not_found' ? msg('errorpage-404-title') : isMaintenance(workspace.error) ? msg('errorpage-503-title') : msg('conv-unavailable-heading')}</h1><p className="muted">{workspaceErrorCopy(msg, workspace.error)}</p></div></div></LegacyShell>;
  }
  const data = workspace.data;
  const routeTab = initialTab ?? (
    location.pathname.endsWith('/arguments') ? 'arguments'
      : location.pathname.endsWith('/informed-voting') ? 'informed-voting'
      : location.pathname.endsWith('/results') ? 'p6-results' : undefined
  );
  if (data.viewer.state === 'join_required') return <NavigationRedirect href={data.links.join} />;
  return (
    <LegacyShell headerMode={data.space === 'demo' ? 'conversation-demo' : 'conversation-real'} headerCrumb={<ConversationCrumb data={data} />} title={msg('conv-doc-title', data.title)}>
      <WorkspaceBody data={data} csrfToken={session.csrfToken} routeTab={routeTab} />
    </LegacyShell>
  );
}
