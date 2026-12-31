import {Component, type ReactNode} from 'react';
import {useQuery, useSuspenseQuery} from '@tanstack/react-query';
import {Navigate, parsePath, useLocation} from 'react-router-dom';

import {requiresLogout} from '../../api/client';
import {isCanonicalClientPath} from '../../client-routes';
import {conversationAboutQuery, sessionQuery} from '../../api/queries';
import {InternalLink} from '../../internal-link';
import {useMessage} from '../../i18n/messages';
import {returnPath} from '../../login-href';
import {LegacyShell} from './legacy-shell';
import {useFocusOnArrival} from './login-prompt';

/** Name the destination from a fresh public About response only. Never reuse
 *  data from a previous identity or a refusal's details. A refused About page
 *  already answered the question, so don't request it a second time. */
function useDestinationTitle(pathname: string, ownSlug?: string) {
  const msg = useMessage();
  const slug = pathname.match(/^\/(?:c|accept)\/([a-z0-9-]+)(?:\/|$)/)?.[1] ?? '';
  const about = useQuery({
    ...conversationAboutQuery(slug),
    queryKey: ['logout-choice-about', slug],
    enabled: Boolean(slug && slug !== ownSlug && !pathname.endsWith('/about')),
    retry: false,
    throwOnError: false,
    staleTime: 0,
    gcTime: 0,
  });
  if (pathname === '/demo') return msg('conv-demo-label');
  if (pathname === '/admin' || pathname === '/site-admin' || pathname.startsWith('/admin/')) {
    return msg('logout-choice-admin');
  }
  if (pathname === '/reminders') return msg('reminder-settings-heading');
  if (slug && about.isSuccess && about.isFetchedAfterMount && about.data.slug === slug) {
    return about.data.title;
  }
  return null;
}

/** Shown to a single-consultation (voucher) account in place of a page that needs another
 *  kind of login (#514). Nothing happens without a click: "Log out and continue" posts to
 *  /logout (CSRF token included) with this page as `next`, so the visitor lands back here,
 *  where the usual login prompt asks for a login if one is needed (#510), with the one-time
 *  logout note. "Back" keeps the account and names the consultation it BELONGS to, from the
 *  session, since the visitor may have arrived from anywhere. */
export function LogoutChoice({next, notice}: {next?: string; notice?: string}) {
  const msg = useMessage();
  const location = useLocation();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const heading = useFocusOnArrival<HTMLHeadingElement>();
  const own = session.voucherConsultation ?? null;
  const destination = next ?? returnPath(location);
  const title = useDestinationTitle(parsePath(destination).pathname ?? '', own?.slug);
  const ownHref = own ? `/c/${encodeURIComponent(own.slug)}` : '/consultations';
  return (
    <LegacyShell title={msg('logout-choice-heading')}>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <h1 ref={heading} tabIndex={-1} style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{msg('logout-choice-heading')}</h1>
        {title && <p aria-live="polite"><strong>{title}</strong></p>}
        <p style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: 0, maxWidth: 520}}>{msg('logout-choice-body')}</p>
        {notice && <p>{notice}</p>}
        <p>{msg('logout-notice-voucher')}</p>
        <form method="post" action={session.links.logout} style={{margin: '18px 0 1.5rem'}}>
          <input type="hidden" name="csrf_token" value={session.csrfToken} />
          <input type="hidden" name="next" value={destination} />
          <button type="submit" className="btn-primary">{msg('logout-choice-confirm')}</button>
        </form>
        <InternalLink href={ownHref} style={{fontSize: 13, color: 'var(--muted)', textDecoration: 'none'}}>
          {own ? msg('logout-choice-back', own.title) : msg('login-prompt-back')}
        </InternalLink>
      </div>
    </LegacyShell>
  );
}

/** A direct login request and the account switch on the consultation list
 *  come here. The logout endpoint also checks the destination server-side. */
export function SwitchAccountPage() {
  const {data: session} = useSuspenseQuery(sessionQuery());
  const location = useLocation();
  if (session.state !== 'voucher') return <Navigate to="/consultations" replace />;
  const next = new URLSearchParams(location.search).get('next') ?? '';
  const {pathname = '', search = ''} = parsePath(next);
  const target = isCanonicalClientPath(pathname) && pathname !== '/switch-account'
    ? returnPath({pathname, search}) : '/consultations';
  return <LogoutChoice next={target} />;
}

/** One refusal for every page and action. A new navigation clears the refusal
 *  so the Back link can open the account's own consultation. */
export class LogoutRequiredBoundary extends Component<
  {locationKey: string; children: ReactNode},
  {error: unknown; locationKey: string}
> {
  state = {error: null, locationKey: this.props.locationKey};

  static getDerivedStateFromProps({locationKey}: {locationKey: string}, state: {locationKey: string}) {
    return state.locationKey === locationKey ? null : {locationKey, error: null};
  }

  static getDerivedStateFromError(error: unknown) {
    return {error};
  }

  render() {
    if (requiresLogout(this.state.error)) return <LogoutChoice />;
    if (this.state.error) throw this.state.error;
    return this.props.children;
  }
}
