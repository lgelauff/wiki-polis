import {useLayoutEffect} from 'react';
import {Navigate} from 'react-router-dom';

import {canonicalClientPath} from '../../client-routes';

/** A full page load, for when the session was replaced: nothing cached for the previous
 *  account survives it. An object, so a test can watch it: jsdom cannot leave the
 *  document. */
export const fullPageLoad = {
  to(href: string) { globalThis.location.assign(href); },
};

export function NavigationRedirect({href}: {href: string}) {
  const clientPath = canonicalClientPath(href);

  useLayoutEffect(() => {
    if (!clientPath) globalThis.location.assign(href);
  }, [clientPath, href]);

  if (clientPath) return <Navigate to={clientPath} replace />;
  return null;
}
