import {useEffect, useRef, useState, type FormEvent, type ReactNode} from 'react';
import {useQuery, useQueryClient, useSuspenseQuery} from '@tanstack/react-query';
import {useLocation, useNavigate, useParams} from 'react-router-dom';

import {consumeLinkedCode, splitLinkedCode} from '../../access-code-link';
import {ApiContractError} from '../../api/client';
import {accessCodePageQuery, enterAccessCode, sessionQuery} from '../../api/queries';
import type {components} from '../../api/schema';
import {InternalLink} from '../../internal-link';
import {useMessage, type Message} from '../../i18n/messages';
import {escapeHtml, richHtml} from '../../i18n/rich-html';
import {isMaintenance, maintenanceCopy} from '../../maintenance';
import {fullPageLoad} from './external-redirect';
import {LegacyShell} from './legacy-shell';
import {useFocusOnArrival} from './login-prompt';

type SwitchDetails = components['schemas']['AccessCodeSwitchDetails'];

/** What was sent, kept in memory while the visitor is asked about the account already
 *  logged in. It is sent again with `confirm` if they agree. */
type Attempt = {code: string; linked: boolean};

type Step =
  | {kind: 'form'; error: string | null}
  | {kind: 'sending'; attempt: Attempt}
  | {kind: 'switch'; attempt: Attempt; details: SwitchDetails}
  | {kind: 'not-found'};

function requiredSlug(value: string | undefined) {
  if (!value) throw new Error('Missing route parameter: slug');
  return value;
}

/** `href` with this page's other query parameters (such as `uselang`), never an access
 *  code. */
function withOtherParams(href: string, search: string): string {
  const rest = splitLinkedCode(search).search;
  return rest ? `${href}${href.includes('?') ? `&${rest.slice(1)}` : rest}` : href;
}

function details<T>(error: ApiContractError): Partial<T> {
  return (error.details ?? {}) as Partial<T>;
}

/** The line under the field for a refused code. `typed`: what was typed stays in the field.
 *  `linked`: a code from a link may be put in the field, to be corrected. One line covers
 *  every code that cannot be used. */
function refusalCopy(msg: Message, error: unknown): {text: string; typed: boolean; linked: boolean} {
  if (!(error instanceof ApiContractError)) {
    return {text: msg('voucher-error-unknown'), typed: true, linked: false};
  }
  switch (error.code) {
    case 'access_code_required':
      return {text: msg('voucher-error-empty'), typed: true, linked: false};
    case 'access_code_too_short':
      return {
        text: msg('voucher-error-too-short',
          details<components['schemas']['AccessCodeTooShortDetails']>(error).minLength ?? 5),
        typed: true,
        linked: true,
      };
    case 'access_code_invalid':
      // A code with I, L, O or U stays in the field with a hint about 1 and 0. Any other
      // miss is taken out of the field.
      return details<components['schemas']['AccessCodeInvalidDetails']>(error).excludedLetters
        ? {text: msg('voucher-invalid-excluded-letters'), typed: true, linked: true}
        : {text: msg('voucher-invalid'), typed: false, linked: false};
    case 'access_code_link_ended':
      return {text: msg('voucher-link-resume-ended'), typed: false, linked: false};
    case 'access_code_already_joined':
      return {text: msg('voucher-already-joined'), typed: false, linked: false};
    case 'access_code_throttled':
      // What was typed stays, to send again after the wait.
      return {
        text: msg('voucher-throttled',
          details<components['schemas']['AccessCodeThrottledDetails']>(error).retryAfterSeconds ?? 60),
        typed: true,
        linked: false,
      };
    default:
      return {text: maintenanceCopy(msg, error) ?? msg('voucher-error-unknown'), typed: true, linked: false};
  }
}

/** The page where an access code is entered: /c/<slug>/v (#368, #454).
 *
 *  A code arrives typed, or in a link as `?v=<code>`. A linked code is taken out of the
 *  address first and then sent exactly like a typed one: in the body of one POST. The
 *  server never redeems on a GET. The page never shows a linked code, except to let the
 *  visitor correct one that cannot be a valid code as written. */
export function AccessCodePage() {
  const slug = requiredSlug(useParams().slug);
  const msg = useMessage();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const page = useQuery(accessCodePageQuery(slug));
  const [typed, setTyped] = useState('');
  const [step, setStep] = useState<Step>({kind: 'form', error: null});
  const input = useRef<HTMLInputElement>(null);
  // False once the visitor has left this page. An answer that arrives after that must
  // not move them away from where they went.
  const onPage = useRef(true);
  useEffect(() => {
    onPage.current = true;
    return () => { onPage.current = false; };
  }, []);

  async function send(attempt: Attempt, confirm = false) {
    setStep({kind: 'sending', attempt});
    try {
      const receipt = await enterAccessCode(slug, {
        code: attempt.code,
        ...(attempt.linked ? {linked: true} : {}),
        ...(confirm ? {confirm: true} : {}),
      }, session.csrfToken);
      if (!onPage.current) {
        // The code was accepted after the visitor left: the session changed, so what
        // the app has cached is read again. No navigation.
        void queryClient.invalidateQueries();
        return;
      }
      // Entering a code replaces the session: the consultation is loaded afresh.
      fullPageLoad.to(withOtherParams(receipt.links.conversation, location.search));
    } catch (error) {
      if (!onPage.current) return;
      if (error instanceof ApiContractError && error.code === 'access_code_switch_required') {
        setStep({kind: 'switch', attempt, details: error.details as SwitchDetails});
        return;
      }
      if (error instanceof ApiContractError && error.code === 'not_found') {
        setStep({kind: 'not-found'});
        return;
      }
      // An expired session has a new CSRF token, and maintenance shows in the session.
      if (isMaintenance(error) || (error instanceof ApiContractError && error.code === 'csrf_failed')) {
        void queryClient.invalidateQueries({queryKey: sessionQuery().queryKey});
      }
      const refusal = refusalCopy(msg, error);
      // A linked code is shown only when it may be corrected.
      if (attempt.linked) setTyped(refusal.linked ? attempt.code : '');
      else if (!refusal.typed) setTyped('');
      setStep({kind: 'form', error: refusal.text});
    }
  }

  // A linked code: out of the address at once, then sent. main.tsx has usually taken it
  // already, before the router existed; the address is checked again here for a
  // navigation inside the app.
  const arrived = useRef(false);
  useEffect(() => {
    if (arrived.current) return;
    arrived.current = true;
    const split = splitLinkedCode(location.search);
    if (split.search !== location.search) {
      navigate({pathname: location.pathname, search: split.search, hash: location.hash}, {replace: true});
    }
    const code = split.code ?? consumeLinkedCode(location.pathname);
    if (code) void send({code, linked: true});
    // Once, on arrival: later renders must not send the code again.
  }, []);

  useEffect(() => {
    if (step.kind === 'form' && step.error) input.current?.focus();
  }, [step]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (step.kind === 'sending') return;
    void send({code: typed, linked: false});
  }

  const notFound = step.kind === 'not-found'
    || (page.error instanceof ApiContractError && page.error.code === 'not_found');
  if (notFound) {
    return (
      <Frame title={msg('conv-unavailable-doc-title')}>
        <h1 style={headingStyle}>{msg('errorpage-404-title')}</h1>
        <p style={bodyStyle}>{msg('errorpage-404-message')}</p>
        <BackLink msg={msg} search={location.search} />
      </Frame>
    );
  }
  if (page.error) {
    return (
      <Frame title={msg('conv-unavailable-doc-title')}>
        <h1 style={headingStyle}>{isMaintenance(page.error) ? msg('errorpage-503-title') : msg('conv-unavailable-heading')}</h1>
        <p style={bodyStyle}>{maintenanceCopy(msg, page.error) ?? msg('conv-unavailable-body')}</p>
        <BackLink msg={msg} search={location.search} />
      </Frame>
    );
  }
  const title = page.data?.title;
  if (title === undefined || (step.kind === 'sending' && step.attempt.linked)) {
    return <Frame title={msg('forbidden-voucher-link')}><p className="loading-state" role="status">{msg('common-loading')}</p></Frame>;
  }

  const docTitle = msg('voucher-page-doc-title', title);

  if (step.kind === 'switch') {
    return (
      <Frame title={docTitle} crumb={title}>
        <SwitchQuestion
          details={step.details}
          search={location.search}
          onConfirm={() => void send(step.attempt, true)}
        />
      </Frame>
    );
  }

  const error = step.kind === 'form' ? step.error : null;
  const sending = step.kind === 'sending';
  return (
    <Frame title={docTitle} crumb={title}>
      <h1 style={headingStyle}>{title}</h1>
      <p style={bodyStyle}>{msg('voucher-page-intro')}</p>
      <form onSubmit={submit} autoComplete="off" noValidate style={{marginTop: 18, maxWidth: 360}}>
        <label htmlFor="access-code" style={{display: 'block', fontSize: 14, fontWeight: 600, color: 'var(--ink)', marginBottom: 4}}>{msg('voucher-page-label')}</label>
        <input
          ref={input}
          id="access-code"
          name="code"
          type="text"
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          autoCapitalize="characters"
          autoComplete="off"
          spellCheck={false}
          autoFocus
          aria-describedby={error ? 'access-code-hint access-code-error' : 'access-code-hint'}
          aria-invalid={error ? true : undefined}
          style={{display: 'block', width: '100%', boxSizing: 'border-box', padding: '.5rem .6rem', border: '1px solid var(--border)', borderRadius: 4, fontSize: 16, fontFamily: 'var(--mono)'}}
        />
        <p className="muted" id="access-code-hint" style={{fontSize: 13, margin: '.35rem 0 0'}}>{msg('voucher-page-hint')}</p>
        {error && <p className="error" id="access-code-error" role="alert">{error}</p>}
        <p style={{margin: '1rem 0 1.5rem'}}>
          <button type="submit" className="btn-primary" disabled={sending}>{msg('voucher-page-submit')}</button>
        </p>
      </form>
      <BackLink msg={msg} search={location.search} />
    </Frame>
  );
}

const headingStyle = {fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'} as const;
const bodyStyle = {color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: 0, maxWidth: 520} as const;

function Frame({title, crumb, children}: {title: string; crumb?: string; children: ReactNode}) {
  const short = crumb && crumb.length > 40 ? `${crumb.slice(0, 39)}…` : crumb;
  return (
    <LegacyShell title={title} {...(short ? {crumb: short} : {})}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>{children}</div>
    </LegacyShell>
  );
}

function BackLink({msg, search}: {msg: Message; search: string}) {
  return (
    <InternalLink href={withOtherParams('/consultations', search)} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>
      {msg('login-prompt-back')}
    </InternalLink>
  );
}

/** Asked before a code replaces the account already logged in in this browser. Nothing
 *  changes until the visitor chooses. The texts depend on what would be logged out: a
 *  Wikimedia account (which stays logged in at Wikimedia itself) or another
 *  single-consultation account, which is named by its own consultation. */
function SwitchQuestion({details, search, onConfirm}: {
  details: SwitchDetails;
  search: string;
  onConfirm: () => void;
}) {
  const msg = useMessage();
  const heading = useFocusOnArrival<HTMLHeadingElement>();
  const own = details.current === 'access-code' ? details.currentConsultation : null;
  // Cancel keeps the account. For a single-consultation account that is its own
  // consultation; otherwise the list, not the consultation page that would ask again.
  const cancel = own
    ? {href: own.href, text: msg('voucher-switch-voucher-cancel')}
    : {href: '/consultations', text: msg('voucher-switch-cancel')};
  return (
    <>
      <div style={{margin: '0 0 1.25rem', maxWidth: 520}}>
        <p style={{fontSize: 17, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .25rem'}}>{details.consultation.title}</p>
        {details.consultation.excerpt && <p style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: 0}}>{details.consultation.excerpt}</p>}
      </div>
      <h1 ref={heading} tabIndex={-1} style={headingStyle}>{msg('voucher-switch-heading')}</h1>
      {own ? (
        <p style={bodyStyle} dangerouslySetInnerHTML={richHtml(msg('voucher-switch-voucher-body',
          escapeHtml(own.title), escapeHtml(details.consultation.title)))} />
      ) : (
        <p style={bodyStyle}>{msg('voucher-switch-body')}</p>
      )}
      <p style={{margin: '18px 0 1.5rem'}}>
        <button type="button" className="btn-primary" onClick={onConfirm}>{msg('voucher-switch-confirm')}</button>
      </p>
      <InternalLink href={withOtherParams(cancel.href, search)} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>{cancel.text}</InternalLink>
    </>
  );
}
