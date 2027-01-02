import {useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode} from 'react';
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
import {PackCheckpoint, PackPause} from './explore-packs';
import {ExploreAnswerReview, isAnswerLocked, useAnswerChange, VoteChoices, voteErrorCopy} from './explore-answers';
import {LegacyArgumentMappingPanel} from './argument-mapping-panel';
import {ReasonsPanel} from './reasons-panel';
import {LegacyInformedVotingPanel} from './informed-voting-panel';
import {LegacyPreliminaryResultsPanel} from './preliminary-results-panel';
import {LegacyIntermediateResultsPanel} from './intermediate-results-panel';
import {StatementCard} from './consultation-cards';
import {LegacyShell} from './legacy-shell';
import {TabSymbol} from './phase-symbol';
import {CheckStep, FarRewordingQuestion, useStatementChecks} from './statement-check-step';
import {InternalLink} from '../../internal-link';
import {LegacyContentFlag} from './legacy-content-flag';
import {PracticeConsent, useClearedByConsent} from './practice-consent';
import {AccessLostNotice, accessLostRefusalCopy} from './access-lost';
import {RevealTimeline} from './reveal-timeline';
import {FeatureToggle} from './feature-toggle';
import {HelpAvailable, HelpCard, nextExploreTip, useHelpPreference, type ExploreTip} from './help-card';
import {WritingTipsButton, WritingTipsNudge, useWritingTips} from './writing-tips';
import {useMessage, type Message} from '../../i18n/messages';
import {choiceLabel, phaseLabel, statementErrorCopy, tabLabel, workspaceErrorCopy} from '../../i18n/server-labels';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {useDateFormat} from '../../i18n/dates';
import {UnclearStatementFlag} from './unclear-statement-flag';
import {LoginPrompt} from './login-prompt';
import {isMaintenance, maintenanceCopy} from '../../maintenance';
import {statementLength, StatementCounter} from './statement-length';

type Workspace = components['schemas']['ConversationWorkspace'];
type WorkspaceTab = components['schemas']['ConversationWorkspaceTab']['key'];
type Explore = components['schemas']['ExploreState'];
type VoteChoice = components['schemas']['ExploreVoteRequest']['choice'];
type ComposerMode = 'suggest' | 'new' | null;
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
          <div style={{background: 'var(--info-fill)', border: '1px solid var(--info-edge)', borderRadius: 8, padding: '1rem 1.25rem', fontSize: 14, color: 'var(--ink)', lineHeight: 1.6, marginBottom: '1.5rem'}}>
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

function ConversationCrumb({data}: {data: Workspace}) {
  const msg = useMessage();
  return (
    <nav className="header-crumb" aria-label={msg('conv-crumb-aria')}>
      <span className="header-crumb-sep">/</span>
      <span>{data.title}</span>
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
 *  the focus, so a held or repeated Enter from the Next statement button would land on it (#505). */
export const VOTE_KEY_GUARD_MS = 1500;

function Progress({progress}: {progress: Explore['progress']}) {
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
  const offersChecks = data.statementChecks.length > 0;
  const checkPreference = useHelpPreference(offersChecks ? 'statementChecks' : undefined, csrfToken);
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
    // Never send a draft for optional checks without a known enabled setting.
    // Submission itself still goes through the usual server validation.
    if (unknownOutcome || !checkPreference.enabled || checkPreference.saving) {
      mutation.mutate('as-typed');
      return;
    }
    const findings = await checks.run(text);
    if (findings !== null && findings.length === 0) mutation.mutate('as-typed');
  }
  const msg = useMessage();
  const preference = useHelpPreference('writingTips', csrfToken);
  const tips = useWritingTips(preference.enabled === true);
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
  const length = statementLength(text);
  const readOnly = checks.step !== null || checks.running || mutation.isPending || unknownOutcome || farRewording;
  const stepId = suggest ? 'composer-suggest-step' : 'composer-newstmt-step';
  const describedBy = [helperId, length.invalid && countId, (checks.step || farRewording) && stepId,
    mutation.error && !farRewording && errorId].filter(Boolean).join(' ');
  function resumeEditing() {
    mutation.reset();
    checks.reset();
    textareaRef.current?.focus();
  }
  return (
    <div id={suggest ? 'composer-suggest' : 'composer-newstmt'} className="v2-composer">
      <div className="v2-composer-header">
        <div>
          <div className="v2-composer-title" id={suggest ? 'composer-suggest-title' : 'composer-newstmt-title'}>{title}</div>
          <div className="v2-composer-helper" id={helperId}>{suggest ? msg('conv-suggest-helper') : msg('conv-newstmt-helper')}{preference.enabled && <>{' '}<WritingTipsButton tips={tips} /></>}</div>
          {/* How many new statements are left shows here, where it matters, not on the row (#503, BB-3). */}
          {!suggest && <div className="v2-composer-quota">{msg('conv-newstmt-remaining', data.newStatement.remaining, data.newStatement.quota)}</div>}
        </div>
        <div className="v2-composer-tools">
          {offersChecks && !checks.running && !checks.step && !farRewording && !unknownOutcome && (
            <FeatureToggle icon="check" name={msg('conv-check-preference')} preference={checkPreference} />
          )}
          <FeatureToggle name={msg('conv-writing-tips')} preference={preference} />
        </div>
      </div>
      {(preference.saveFailed || checkPreference.saveFailed) && <p role="alert" className="error">{msg('conv-feature-save-failed')}</p>}
      <textarea ref={textareaRef} readOnly={readOnly} className="v2-composer-textarea"
        aria-labelledby={suggest ? 'composer-suggest-title' : 'composer-newstmt-title'} aria-describedby={describedBy}
        aria-invalid={textRejected || length.invalid || undefined}
        placeholder={suggest ? msg('conv-suggest-placeholder') : msg('conv-newstmt-placeholder')}
        value={text} onChange={(event) => setText(event.target.value)}
        onFocus={(event) => { if (suggest && text === original) event.currentTarget.select(); }} autoFocus />
      <div className="statement-feedback">
        {preference.enabled && <WritingTipsNudge text={text} tips={tips} paused={readOnly} />}
        <StatementCounter length={length} id={countId} />
      </div>
      <div className="v2-composer-footer">
        <span className="v2-composer-hint">{suggest ? msg('conv-suggest-hint') : msg('conv-newstmt-hint')}</span>
        <div className="v2-composer-btns">
          {/* A statement on its way cannot be called back, and its answer has to land in this box. */}
          <button type="button" className="btn-small btn-muted" disabled={mutation.isPending} onClick={onCancel}>{msg('common-cancel')}</button>
          {checks.step === null && !farRewording && <button type="button" className="propose-submit-btn" disabled={checks.running || mutation.isPending || !length.fits || (suggest && text.trim() === original.trim())} onClick={() => { void submit(); }}>{checks.running ? msg('conv-check-running') : msg('conv-composer-submit-first')}</button>}
          {/* The button's own text changes too; this says it to a screen reader. */}
          <span className="sr-only" role="status">{checks.running ? msg('conv-check-running') : ''}</span>
        </div>
      </div>
      {checks.step !== null && !farRewording && (
        <CheckStep id={stepId} findings={checks.step} submitting={mutation.isPending} tips={preference.enabled ? tips : null}
          onUse={(suggestion) => { setText(suggestion); resumeEditing(); }}
          onEdit={resumeEditing}
          onSubmit={() => mutation.mutate('as-typed')} />
      )}
      {farRewording && (
        <FarRewordingQuestion id={stepId} submitting={mutation.isPending}
          canSubmitAsNew={newStatementUnlocked && data.newStatement.remaining > 0}
          onConfirm={() => mutation.mutate('confirmed')}
          onSubmitAsNew={() => mutation.mutate('as-new')}
          onEdit={resumeEditing} />
      )}
      {mutation.error && !farRewording && <p className="error" id={errorId} role="alert">{accessLostRefusalCopy(msg, mutation.error) ?? statementErrorCopy(msg, mutation.error)}</p>}
    </div>
  );
}

/** The row under the card after a vote (#503): Reword | Next statement | Propose, with the
 *  middle one filled and focused. Before the first vote there is no row. When every
 *  statement is answered, only Propose is left. The side buttons carry their full names
 *  and wrap inside the button on a narrow phone. */
function NextStepRow({allDone, nextLabel, thresholdUnlocked, closed, canPropose, votesUntilUnlock, canSuggest, onSuggest, onNext, onNew}: {
  allDone: boolean;
  nextLabel: string;
  thresholdUnlocked: boolean;
  /** The organizer closed new statements by hand (#304 part a); rewording stays open. */
  closed: boolean;
  canPropose: boolean;
  votesUntilUnlock: number;
  /** False for a meta statement: it is the organizer's wording and cannot be reworded (#415). */
  canSuggest: boolean;
  onSuggest: () => void;
  onNext: (() => void) | undefined;
  onNew: () => void;
}) {
  const msg = useMessage();
  // Until Propose can be used, its place says why, as text (BB-2): no button that does nothing.
  const availability = closed
    ? msg('conv-newstmt-closed')
    : !thresholdUnlocked
      ? msg('conv-newstmt-unlocks-more', votesUntilUnlock)
      : msg('conv-newstmt-limit-reached');
  const showSuggest = canSuggest && !allDone;
  return (
    <div className={`v2-triad${allDone ? ' v2-triad--alldone' : ''}`} id="v2-triad">
      <div className="v2-triad-label" id="v2-triad-label" aria-live="polite">{allDone ? msg('conv-triad-alldone-label') : msg('conv-triad-active-label')}</div>
      <div className={`v2-next-row${allDone ? ' v2-next-row--one' : showSuggest ? '' : ' v2-next-row--two'}`} role="group" aria-labelledby="v2-triad-label">
        {showSuggest && <button type="button" className="v2-next-btn" id="triad-suggest" onClick={onSuggest}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8" /><path d="M14 7h7v7" /></svg>
          <span>{msg('conv-triad-suggest-title')}</span>
        </button>}
        {!allDone && <button type="button" className="v2-next-btn v2-next-btn--primary" id="triad-next" aria-disabled={!onNext} onClick={onNext}>
          <span>{nextLabel}</span>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14" /><path d="M13 5l7 7-7 7" /></svg>
        </button>}
        {canPropose
          ? <button type="button" className="v2-next-btn" id="triad-newstmt" onClick={onNew}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
            <span>{msg('conv-triad-newstmt-title')}</span>
          </button>
          : <p className="v2-next-locked" id="triad-newstmt-locked" tabIndex={-1}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
            <span className="sr-only">{msg('conv-triad-newstmt-title')}</span> <span>{availability}</span>
          </p>}
      </div>
    </div>
  );
}

function ExplorePanel({slug, csrfToken, accessLost}: {slug: string; csrfToken: string; accessLost: boolean}) {
  const msg = useMessage();
  const {data, refetch} = useSuspenseQuery(exploreStateQuery(slug));
  const order = useHelpPreference('groupRewordings', csrfToken);
  const answerChange = useAnswerChange(slug, csrfToken);
  // Next statement closes the list of earlier answers: hold it while a change there is being sent.
  const holdNext = order.saving || answerChange.replace.isPending;
  const original = data.currentStatement?.originalStatement;
  const [storedReceipt, setReceipt] = useState<components['schemas']['ExploreVoteReceipt'] | null>(null);
  const [storedPack, setPack] = useState<{statementId: number; pack: components['schemas']['ExplorePack']}>();
  const [reviewingPack, setReviewingPack] = useState(false);
  const [passedPack, setPassedPack] = useState<number>();
  const [recordedVoteFor, setRecordedVoteFor] = useState<number | null>(null);
  const [composer, setComposer] = useState<ComposerMode>(null);
  const [submitted, setSubmitted] = useState(false);
  const [offeredTips, setOfferedTips] = useState<ExploreTip[]>([]);
  const [loadingNext, setLoadingNext] = useState(false);
  // The error behind a failed reload of the next card, or null; false while none failed.
  const [nextFailed, setNextFailed] = useState<unknown>(false);
  const nextPending = useRef(false);
  // Set when Next statement went on, so the focus can follow when no card is left (#503).
  const movedOn = useRef(false);
  const statementId = data.currentStatement?.id ?? null;
  // A receipt belongs to the card it was given for: the next card never shows it, even in the
  // render before Next statement has finished.
  const receipt = storedReceipt && storedReceipt.statementId === statementId ? storedReceipt : null;
  // So does a checkpoint, but it stays while the response on that card is changed.
  const pack = storedPack?.statementId === statementId ? storedPack?.pack : undefined;
  // #505: a double click, or a held Enter, on Next statement must not answer a card unread.
  // - While the next card loads, the old card keeps its receipt (no vote buttons), and Next
  //   statement does nothing more. From the moment it is pressed until the next card is on screen,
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
      if (nextReceipt.pack) {
        setPack({statementId: nextReceipt.statementId, pack: nextReceipt.pack});
        setReviewingPack(false);
      }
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
      // The old card keeps its receipt, so Next statement is right there to try again.
      setNextFailed(result.error ?? true);
      return;
    }
    // A changed vote, a cancelled draft or a failed Next still belongs to this response.
    // A finished pack hid the tip, so that one is still to come.
    if (tip && !pack) setOfferedTips([...offeredTips, tip]);
    movedOn.current = true;
    answerChange.edit(null);
    setReceipt(null);
    setComposer(null);
    setSubmitted(false);
    setRecordedVoteFor(null);
    setPack(undefined);
    setReviewingPack(false);
  }
  // With results during Explore (Settings > Beta), the stop after a pack comes from the server,
  // so a reload or another device stops at the same point. It lasts until the next answer.
  const pause = data.pack && data.pack.number !== passedPack && !receipt ? data.pack : undefined;
  function leavePause() {
    setPassedPack(data.pack?.number);
    // The card appears only now: the second click of a double click must not answer it.
    voteGuard.current = {shownAt: statementId === null ? null : performance.now(), awaitingNext: false};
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
  const canSuggest = data.capabilities.suggestWording;
  const canPropose = !data.newStatement.closed && thresholdUnlocked && data.newStatement.remaining > 0;
  const tip = nextExploreTip(offeredTips, {
    next: !allDone, reword: !allDone && canSuggest, propose: canPropose,
    justUnlocked: completed === data.newStatement.unlockAfter || progress.allDone,
  });
  // Next statement takes the focus after a response, so Enter goes on (#503). Once no card is
  // left, the focus goes to what is left in the row: Propose, or the text that says why it is
  // locked, rather than falling to the page when Next statement goes away.
  useEffect(() => {
    if (composer || submitted || pack || pause) return;
    if (receipt) {
      document.getElementById('triad-next')?.focus();
    } else if (allDone && movedOn.current) {
      movedOn.current = false;
      (document.getElementById('triad-newstmt') ?? document.getElementById('triad-newstmt-locked'))?.focus();
    }
  }, [allDone, composer, pack, pause, receipt, submitted]);
  const rowShown = !pause && !composer && !submitted && (receipt !== null || allDone);
  const checkpoint = receipt && rowShown ? pack : undefined;
  const reading = Boolean(checkpoint && reviewingPack);
  const nextLabel = !checkpoint ? msg('conv-triad-next-title')
    : checkpoint.next ? msg('conv-pack-next', checkpoint.next) : msg('conv-pack-finish');
  return (
    <div className="voting-col">
      <div id="particiapi-client" aria-busy={loadingNext}>
        <Progress progress={progress} />
        <p className="sr-only" id="statement-live" role="status" aria-live="polite">
          {!pause && original !== undefined && <>{msg('conv-vote-rewording')}. </>}
          {!pause && data.currentStatement?.text}
        </p>
        {pause && <PackPause key={pause.number} slug={slug} csrfToken={csrfToken} pack={pause} onNext={leavePause} />}
        {!pause && !reading && !allDone && data.currentStatement && (
          <StatementCard text={data.currentStatement.text} isMeta={data.currentStatement.isMeta}
            flag={<LegacyContentFlag slug={slug} target={{contentType: 'statement', targetId: data.currentStatement.id}} csrfToken={csrfToken} corner />}>
            {/* The response takes the vote buttons' place (#503), which keep their height
                under it, unseen and unreachable: the row below never lands where a vote
                button was, so a double click cannot go on by accident (#505). */}
            {original === null && <p className="muted">{msg('conv-vote-rewording')}</p>}
            {original && (
              <details key={data.currentStatement.id} className="statement-original">
                <summary>{msg('conv-vote-rewording')}</summary>
                <blockquote dir="auto">{original}</blockquote>
              </details>
            )}
            <div className={`vote-band${receipt ? ' vote-band--voted' : ''}`}>
              {receipt
                ? <div className="vote-band-buttons" aria-hidden="true" inert><VoteChoices disabled focus={false} onVote={() => undefined} /></div>
                : <VoteChoices disabled={vote.isPending} focus={!accessLost} onVote={castVote} />}
              {receipt && (
                <p className="voted-badge" data-type={receipt.choice === 'pass' ? 'neutral' : receipt.choice}>
                  <span className="voted-badge-check"><svg width="7" height="7" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M2 6.5L4.8 9L10 3.5" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg></span> <span id="voted-label">{msg('conv-vote-you-voted', choiceLabel(msg, receipt.choice))}</span>
                  <button type="button" className="change-vote-btn" onClick={() => setReceipt(null)}>{msg('conv-vote-change')}</button>
                </p>
              )}
            </div>
          </StatementCard>
        )}

        {checkpoint && <PackCheckpoint slug={slug} csrfToken={csrfToken} pack={checkpoint}
          reviewing={reading} onReview={setReviewingPack} />}
        {reading && <button type="button" className="propose-next-btn" disabled={loadingNext || holdNext}
          onClick={next}>{nextLabel}</button>}
        {rowShown && !reading && <HelpCard feature={checkpoint ? undefined : tip} csrfToken={csrfToken}
          pointer={allDone ? 'middle' : tip === 'proposeTip' ? 'end' : tip === 'rewordTip' ? 'start' : 'middle'}>
          <NextStepRow allDone={allDone} nextLabel={nextLabel} thresholdUnlocked={thresholdUnlocked} closed={data.newStatement.closed}
            canPropose={canPropose} votesUntilUnlock={votesUntilUnlock} canSuggest={canSuggest}
            onSuggest={() => setComposer('suggest')} onNext={holdNext ? undefined : () => void next()} onNew={() => setComposer('new')} />
        </HelpCard>}
        {rowShown && !reading && receipt && !accessLost && (
          <UnclearStatementFlag key={receipt.statementId} slug={slug} statementId={receipt.statementId}
            csrfToken={csrfToken} disabled={loadingNext} />
        )}
        {composer && <Composer mode={composer} data={data} newStatementUnlocked={!data.newStatement.closed && (thresholdUnlocked || data.newStatement.unlocked)} slug={slug} csrfToken={csrfToken} onCancel={() => setComposer(null)} onSubmitted={() => { setComposer(null); setSubmitted(true); }} />}
        {submitted && (
          <div id="propose-submitted" className="propose-submitted" role="status">
            <span className="check-pill">✓</span><span className="propose-submitted-label">{msg('conv-proposed')}</span>
            <button type="button" className="propose-next-btn" disabled={holdNext} onClick={next}>{msg('conv-propose-next')} <span className="dir-glyph" aria-hidden="true">→</span></button>
          </div>
        )}
        {!pause && !allDone && (order.enabled !== undefined || order.readFailed) && (
          <div className="statement-family-order" aria-busy={order.saving}>
            <span>{msg('conv-group-rewordings')}</span>
            <FeatureToggle name={msg('conv-group-rewordings')} preference={order} disabled={loadingNext} />
            {order.saveFailed && <p role="alert" className="error">{msg('conv-feature-save-failed')}</p>}
          </div>
        )}
        {allDone && !pause && (
          <div id="all-done-msg" className="all-done-msg">
            <p className="all-done-label">{data.progress.total === 0 ? msg('conv-nostatements-label') : msg('conv-alldone-label')}</p>
            {data.newStatement.unlocked && <p className="all-done-sub">{msg('conv-alldone-sub')}</p>}
          </div>
        )}
        {vote.error && <div id="conv-error" role="alert"><p className="muted">{voteErrorCopy(msg, vote.error)}</p>
          {/* Trying again cannot work here: another tab or device opened the results. */}
          {isAnswerLocked(vote.error) && <button type="button" className="propose-next-btn" disabled={loadingNext || holdNext}
            onClick={() => { vote.reset(); void next(); }}>{msg('conv-triad-next-title')}</button>}
        </div>}
        {nextFailed !== false && <div id="conv-next-error" role="alert"><p className="muted">{maintenanceCopy(msg, nextFailed) ?? msg('conv-unavailable-body')}</p></div>}
      </div>
      {!reading && data.progress.completed > 0 && (
        <ExploreAnswerReview key={pause ? `pause-${pause.number}` : statementId ?? 'done'} paused={Boolean(pause)} slug={slug} change={answerChange}
          currentId={statementId} canChange={!accessLost && data.capabilities.vote}
          busy={loadingNext || vote.isPending} />
      )}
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

function WorkspaceBody({data, csrfToken, routeTab, preliminaryResults}: {
  data: Workspace; csrfToken: string; routeTab: WorkspaceTab | undefined; preliminaryResults?: ReactNode;
}) {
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
      {data.status === 'closed' && data.links.results && <HelpCard feature="reportTip" csrfToken={csrfToken} />}
      {data.status === 'paused' && <div className="landing-section"><p className="muted">{msg('conv-paused')}</p></div>}
      {data.status === 'open' && data.tabs.length === 0 && <div className="landing-section"><p className="muted">{data.cleanup ? msg('conv-cleanup') : msg('conv-nothing-available')}</p></div>}
      {data.tabs.length > 0 && (
        <>
          {data.practiceConsent && <PracticeConsent slug={data.slug} prompt={data.practiceConsent} csrfToken={csrfToken} />}
          {data.tabs.length > 1 && <div className="tab-bar" role="tablist" onKeyDown={keyDown}>{data.tabs.map((tab, index) => <button key={tab.key} ref={(element) => { tabRefs.current[index] = element; }} id={`tab-btn-${tab.key}`} className={`tab-btn${activeTab === tab.key ? ' tab-btn--active' : ''}`} role="tab" data-tab={`tab-${tab.key}`} aria-controls={`tab-${tab.key}`} aria-selected={activeTab === tab.key} tabIndex={activeTab === tab.key ? 0 : -1} onClick={() => setActiveTab(tab.key)}><TabSymbol tab={tab.key} />{tabLabel(msg, tab.key, tab.label)}</button>)}</div>}
          {data.tabs.map((tab) => <div key={tab.key} id={`tab-${tab.key}`} className={`tab-panel${tab.key === 'arguments' ? ' arguments-tab' : ''}${activeTab === tab.key ? ' tab-panel--active' : ' tab-panel--hidden'}`} role="tabpanel" aria-labelledby={`tab-btn-${tab.key}`}>{activeTab === tab.key && (tab.key === 'vote' ? <ExplorePanel slug={data.slug} csrfToken={csrfToken} accessLost={Boolean(data.accessLost)} /> : tab.key === 'results' ? <LegacyIntermediateResultsPanel slug={data.slug} csrfToken={csrfToken} /> : tab.key === 'arguments' ? (data.argumentsVersion === 'beta' ? <ReasonsPanel slug={data.slug} csrfToken={csrfToken} /> : <LegacyArgumentMappingPanel slug={data.slug} csrfToken={csrfToken} />) : tab.key === 'informed-voting' ? <LegacyInformedVotingPanel workspace={data} csrfToken={csrfToken} /> : tab.key === 'p6-results' ? (preliminaryResults ?? <LegacyPreliminaryResultsPanel slug={data.slug} />) : <div className="landing-section"><p className="muted">{tabLabel(msg, tab.key, tab.label)}</p></div>)}</div>)}
        </>
      )}
      {data.outroHtml && <div className="outro-text" dangerouslySetInnerHTML={{__html: data.outroHtml}} />}
    </div>
  );
}

export function ConversationWorkspacePage({initialTab, preliminaryResults}: {
  initialTab?: WorkspaceTab; preliminaryResults?: ReactNode;
} = {}) {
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
      <HelpAvailable.Provider value={!data.accessLost && !data.practiceConsent}>
        <WorkspaceBody data={data} csrfToken={session.csrfToken} routeTab={routeTab} preliminaryResults={preliminaryResults} />
      </HelpAvailable.Provider>
    </LegacyShell>
  );
}
