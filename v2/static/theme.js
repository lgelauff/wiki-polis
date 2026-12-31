/* Sets <html data-theme> to light or dark before the page is drawn (#721).
 * Loaded as a plain blocking script in frontend/index.html, so there is no flash of the
 * other theme. The choice stays in this browser. Without one, the device setting applies.
 * The theme menu (frontend/src/theme-menu.tsx) sends "proto-theme" when the choice changes. */
(function () {
  var root = document.documentElement;
  var device = window.matchMedia('(prefers-color-scheme: dark)');

  function apply(choice) {
    if (choice !== 'light' && choice !== 'dark') choice = 'auto';
    root.dataset.themeChoice = choice;
    root.dataset.theme = choice === 'auto' ? (device.matches ? 'dark' : 'light') : choice;
  }

  var saved = null;
  try { saved = localStorage.getItem('theme'); } catch (e) { /* Storage can be unavailable. */ }
  apply(saved);

  device.addEventListener('change', function () { apply(root.dataset.themeChoice); });
  // Another tab changed the choice. A null key means all storage was cleared.
  window.addEventListener('storage', function (event) {
    if (event.key === 'theme' || event.key === null) apply(event.newValue);
  });
  window.addEventListener('proto-theme', function (event) {
    apply(event.detail);
    try { localStorage.setItem('theme', root.dataset.themeChoice); } catch (e) { /* Lasts until reload. */ }
  });
})();
