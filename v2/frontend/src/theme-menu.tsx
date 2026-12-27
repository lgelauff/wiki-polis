import {useSyncExternalStore} from 'react';

import {useMessage} from './i18n/messages';

// static/theme.js listens first, so the page already carries the new choice here.
function subscribe(notify: () => void) {
  window.addEventListener('proto-theme', notify);
  window.addEventListener('storage', notify);
  return () => {
    window.removeEventListener('proto-theme', notify);
    window.removeEventListener('storage', notify);
  };
}

/** Follow the device, or always use the light or dark theme (#721). */
export function ThemeMenu({className}: {className: string}) {
  const msg = useMessage();
  const choice = useSyncExternalStore(subscribe, () => document.documentElement.dataset.themeChoice ?? 'auto');
  return (
    <select
      className={className}
      value={choice}
      aria-label={msg('base-theme-label')}
      onChange={(event) => window.dispatchEvent(new CustomEvent('proto-theme', {detail: event.target.value}))}
    >
      <option value="auto">{msg('base-theme-auto')}</option>
      <option value="light">{msg('base-theme-light')}</option>
      <option value="dark">{msg('base-theme-dark')}</option>
    </select>
  );
}
