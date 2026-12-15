/** A linked access code: /c/<slug>/v?v=<code>.
 *
 *  The code is a credential. It is taken out of the address before anything else can read
 *  the address: the router, the language switcher, a login link, a bookmark, a reload. It
 *  is kept in memory only, until the code page sends it in the body of the entry request.
 *  It is never written to storage, a query cache key or a link.
 *
 *  This cannot clear what already saw the address: the browser's history list and the
 *  request log of a proxy in front of the site. */

const CODE_PAGE = /^\/c\/[^/]+\/v$/;

let taken: {pathname: string; code: string} | null = null;

/** `search` without any `v`, and the first non-empty `v` it held. Other parameters, such
 *  as `uselang`, stay. */
export function splitLinkedCode(search: string): {code: string | null; search: string} {
  const params = new URLSearchParams(search);
  const code = params.getAll('v').map((value) => value.trim()).find(Boolean) ?? null;
  if (!params.has('v')) return {code: null, search};
  params.delete('v');
  const rest = params.toString();
  return {code, search: rest ? `?${rest}` : ''};
}

/** Remember a code for the code page at `pathname`. */
export function holdLinkedCode(pathname: string, code: string): void {
  taken = {pathname, code};
}

/** At start-up, before the router exists: take `v` out of the address of a code page. */
export function takeLinkedCodeFromAddress(): void {
  const {pathname, search, hash} = globalThis.location;
  if (!CODE_PAGE.test(pathname)) return;
  const split = splitLinkedCode(search);
  if (split.search === search) return;
  globalThis.history.replaceState(globalThis.history.state, '', `${pathname}${split.search}${hash}`);
  if (split.code) holdLinkedCode(pathname, split.code);
}

/** The code taken for the code page at `pathname`, once. */
export function consumeLinkedCode(pathname: string): string | null {
  if (!taken || taken.pathname !== pathname) return null;
  const {code} = taken;
  taken = null;
  return code;
}
