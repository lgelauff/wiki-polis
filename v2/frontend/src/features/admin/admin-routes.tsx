import {useSuspenseQuery} from '@tanstack/react-query';
import {Navigate, useLocation, useParams} from 'react-router-dom';
import type {ReactNode} from 'react';

import {sessionQuery} from '../../api/queries';
import {InternalLink} from '../../internal-link';
import {useMessage} from '../../i18n/messages';
import {AdminAccessBoundary} from './admin-access-boundary';
import {AdminCatalogPage} from './admin-catalog-page';
import {AdminHomePage} from './admin-home-page';
import {AdminFeaturedPage} from './admin-featured-page';
import {AdminInvitationsPage} from './admin-invitations-page';
import {AdminLogPage} from './admin-log-page';
import {AdminLifecyclePage} from './admin-lifecycle-page';
import {AdminModerationFlagsPage} from './admin-moderation-flags-page';
import {AdminModerationPeoplePage} from './admin-moderation-people-page';
import {AdminModerationQueuePage} from './admin-moderation-queue-page';
import {AdminParticipantsPage} from './admin-participants-page';
import {AdminReportPreviewPage} from './admin-report-preview-page';
import {AdminRolesPage} from './admin-roles-page';
import {AdminBetaPage} from './admin-beta-page';
import {AdminSettingsPage} from './admin-settings-page';
import {AdminAccessCodesPage} from './admin-access-codes-page';
import {AdminArgumentsPage} from './admin-arguments-page';
import {AdminStatementsPage} from './admin-statements-page';
import {AdminTerminationPage} from './admin-termination-page';
import {useLoginHref} from '../../login-href';

function OrbitMark() {
  return (
    <svg className="brand__orbit" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.2" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <ellipse cx="12" cy="12" rx="9" ry="3.5" />
      <ellipse cx="12" cy="12" rx="3.5" ry="9" />
    </svg>
  );
}

function AdminHeader() {
  const msg = useMessage();
  const {data: session} = useSuspenseQuery(sessionQuery());
  const login = useLoginHref(session.links.login);
  return (
    <header className="app-header">
      <div className="app-header__inner">
        <InternalLink className="brand" href="/">
          <OrbitMark />
          <span>Proto</span>
          <span className="brand__beta">{msg('admin-termination-prototype')}</span>
        </InternalLink>
        <nav className="admin-mode" aria-label={msg('admin-shell-switch-aria')}>
          <strong><InternalLink href="/admin">{msg('admin-home-heading')}</InternalLink></strong>
          <InternalLink href="/consultations">{msg('admin-shell-participant')}</InternalLink>
        </nav>
        {session.state === 'anonymous' ? (
          <InternalLink className="account-link" href={login}>{msg('base-log-in')}</InternalLink>
        ) : (
          <form method="post" action={session.links.logout} className="account-form">
            <span>{session.state === 'voucher' ? msg('base-single-consultation-account') : session.user?.username ?? msg('base-mode-demo')}</span>
            <input type="hidden" name="csrf_token" value={session.csrfToken} />
            <button type="submit">{msg('base-log-out')}</button>
          </form>
        )}
      </div>
    </header>
  );
}

function requiredConversationId(value: string | undefined): number {
  if (!value) throw new Error('Missing route parameter: conversationId');
  return Number(value);
}

function Protected({children}: {children: ReactNode}) {
  return <AdminAccessBoundary>{children}</AdminAccessBoundary>;
}

type AdminRouteKind =
  | 'catalog'
  | 'home'
  | 'log'
  | 'lifecycle'
  | 'moderation-featured'
  | 'moderation-flags'
  | 'moderation-people'
  | 'moderation-queue'
  | 'participants'
  | 'report-preview'
  | 'settings-access'
  | 'settings-basics'
  | 'settings-invitations'
  | 'settings-roles'
  | 'settings-beta'
  | 'settings-vouchers'
  | 'arguments'
  | 'statements'
  | 'termination';

function AdminRouteContent({kind}: {kind: AdminRouteKind}) {
  const {conversationId: rawConversationId} = useParams();
  const {data: session} = useSuspenseQuery(sessionQuery());
  if (kind === 'catalog') return <AdminCatalogPage csrfToken={session.csrfToken} />;
  if (kind === 'home') return <AdminHomePage />;

  const conversationId = requiredConversationId(rawConversationId);
  switch (kind) {
    case 'log':
      return <AdminLogPage key={conversationId} conversationId={conversationId} />;
    case 'lifecycle':
      return <AdminLifecyclePage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'settings-basics':
      return <AdminSettingsPage conversationId={conversationId} csrfToken={session.csrfToken} tab="basics" />;
    case 'settings-access':
      return <AdminSettingsPage conversationId={conversationId} csrfToken={session.csrfToken} tab="access" />;
    case 'report-preview':
      return <AdminReportPreviewPage conversationId={conversationId} siteAdmin={session.capabilities.administerSite} />;
    case 'termination':
      return <><AdminHeader /><AdminTerminationPage conversationId={conversationId} csrfToken={session.csrfToken} /></>;
    case 'arguments':
      return <AdminArgumentsPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'statements':
      return <AdminStatementsPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'participants':
      return <AdminParticipantsPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'moderation-queue':
      return <AdminModerationQueuePage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'moderation-flags':
      return <AdminModerationFlagsPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'moderation-featured':
      return <AdminFeaturedPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'moderation-people':
      return <AdminModerationPeoplePage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'settings-invitations':
      return <AdminInvitationsPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'settings-vouchers':
      return <AdminAccessCodesPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'settings-roles':
      return <AdminRolesPage conversationId={conversationId} csrfToken={session.csrfToken} />;
    case 'settings-beta':
      return <AdminBetaPage conversationId={conversationId} csrfToken={session.csrfToken} />;
  }
}

function AdminRoute({kind}: {kind: AdminRouteKind}) {
  return <Protected><AdminRouteContent kind={kind} /></Protected>;
}

/** `/site-admin`: the site admin dashboard (#479), at its own address since #538. */
export const AdminCatalogRoute = () => <AdminRoute kind="catalog" />;
/** `/admin`: Admin home (#538), for everyone with a role and for site admins. */
export const AdminHomeRoute = () => <AdminRoute kind="home" />;
export const AdminLogRoute = () => <AdminRoute kind="log" />;
export const AdminLifecycleRoute = () => <AdminRoute kind="lifecycle" />;
export const AdminSettingsBasicsRoute = () => <AdminRoute kind="settings-basics" />;
export const AdminSettingsAccessRoute = () => <AdminRoute kind="settings-access" />;
export const AdminSettingsInvitationsRoute = () => <AdminRoute kind="settings-invitations" />;
export const AdminSettingsVouchersRoute = () => <AdminRoute kind="settings-vouchers" />;
export const AdminSettingsRolesRoute = () => <AdminRoute kind="settings-roles" />;
export const AdminSettingsBetaRoute = () => <AdminRoute kind="settings-beta" />;

/** An old admin path that now lives under a section: `<Navigate replace>` to the new one,
 *  so the links the server still builds keep working without a second copy of every path
 *  in `v2/app.py`. */
export function AdminRedirectRoute({to}: {to: (conversationId: string) => string}) {
  const {conversationId} = useParams();
  const {search, hash} = useLocation();
  if (!conversationId) throw new Error('Missing route parameter: conversationId');
  // The query string and fragment go along, as with the settings index below.
  return <Navigate replace to={{pathname: to(conversationId), search, hash}} />;
}

/** `…/settings` is the URL the lifecycle page and the sidebar still link to; Settings has
 *  tabs, so the bare path lands on Basics. `<Navigate replace>` keeps the old path out of the
 *  history: Back returns to wherever the organizer came from, not to this hop. The target is
 *  relative, so `/app/admin/…` stays in its own route group; the query string (a
 *  `?uselang=`) and the fragment go along, as they would through a server redirect. */
export function AdminSettingsIndexRoute() {
  return <AdminSectionIndexRoute firstTab="basics" />;
}

/** The bare path of a tabbed section lands on the first tab of its strip, the way
 *  `…/settings` lands on Basics: `…/moderation` on Queue (`moderationTabs`) and `…/content`
 *  on Statements (`contentTabs`). Relative, so `/app/admin/…` stays in its own group, and
 *  the query string and fragment go along. */
export function AdminSectionIndexRoute({firstTab}: {firstTab: string}) {
  const {search, hash} = useLocation();
  return <Navigate replace to={{pathname: firstTab, search, hash}} />;
}
export const AdminTerminationRoute = () => <AdminRoute kind="termination" />;
/** `…/report-preview`: the organizers' and site admins' preview of the results report, never published. */
export const AdminReportPreviewRoute = () => <AdminRoute kind="report-preview" />;
export const AdminArgumentsRoute = () => <AdminRoute kind="arguments" />;
export const AdminStatementsRoute = () => <AdminRoute kind="statements" />;
export const AdminParticipantsRoute = () => <AdminRoute kind="participants" />;
export const AdminModerationQueueRoute = () => <AdminRoute kind="moderation-queue" />;
export const AdminModerationFlagsRoute = () => <AdminRoute kind="moderation-flags" />;
export const AdminModerationFeaturedRoute = () => <AdminRoute kind="moderation-featured" />;
export const AdminModerationPeopleRoute = () => <AdminRoute kind="moderation-people" />;
