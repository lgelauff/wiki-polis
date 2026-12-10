export const loadAccessCodePage = () => import('./features/legacy/access-code-page');
export const loadAdminRoutes = () => import('./features/admin/admin-routes');
export const loadConversationReadPages = () => import('./features/legacy/conversation-read-pages');
export const loadGuidancePages = () => import('./features/legacy/guidance-pages');
export const loadIdentityRevealPage = () => import('./features/legacy/identity-reveal-page');
export const loadParticipationEntryPage = () => import('./features/legacy/participation-entry-page');
export const loadPrivacyPage = () => import('./features/legacy/privacy-page');
export const loadResultsPage = () => import('./features/results/results-page');

export type RouteChunk =
  | 'access-code'
  | 'admin'
  | 'conversation-read'
  | 'guidance'
  | 'identity-reveal'
  | 'participation-entry'
  | 'privacy'
  | 'results';

const chunkLoaders: Record<RouteChunk, () => Promise<unknown>> = {
  'access-code': loadAccessCodePage,
  admin: loadAdminRoutes,
  'conversation-read': loadConversationReadPages,
  guidance: loadGuidancePages,
  'identity-reveal': loadIdentityRevealPage,
  'participation-entry': loadParticipationEntryPage,
  privacy: loadPrivacyPage,
  results: loadResultsPage,
};

export function routeChunkForPath(clientPath: string): RouteChunk | null {
  const pathname = clientPath.split(/[?#]/, 1)[0] ?? '';
  if (pathname === '/admin' || pathname === '/site-admin' || pathname.startsWith('/admin/')) return 'admin';
  if (pathname === '/help/statements' || pathname === '/help/arguments') return 'guidance';
  if (pathname === '/privacy') return 'privacy';
  if (/^\/accept\/[^/]+$/.test(pathname)) return 'participation-entry';
  if (/^\/c\/[^/]+\/report$/.test(pathname)) return 'results';
  if (/^\/c\/[^/]+\/reveal$/.test(pathname)) return 'identity-reveal';
  if (/^\/c\/[^/]+\/v$/.test(pathname)) return 'access-code';
  if (/^\/c\/[^/]+\/(?:about|moderation-log|outputs\/[^/]+)$/.test(pathname)) {
    return 'conversation-read';
  }
  return null;
}

export function prefetchClientRoute(clientPath: string): void {
  const chunk = routeChunkForPath(clientPath);
  if (chunk) void chunkLoaders[chunk]().catch(() => undefined);
}
