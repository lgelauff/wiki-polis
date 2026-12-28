import {useLocale, useMessage} from '../../i18n/messages';

/** Keep the join form intact and let Wikimedia offer the policy in the reader’s language.
 *  The privacy notice is in English, so the link needs its own language there. */
export function ConductLink() {
  const msg = useMessage();
  const locale = useLocale();
  return (
    <a href="https://foundation.wikimedia.org/wiki/Special:MyLanguage/Policy:Universal_Code_of_Conduct"
      lang={locale} dir="auto" target="_blank" rel="noopener noreferrer">
      {msg('common-universal-code-of-conduct')}{' '}<span className="sr-only">{msg('common-opens-in-new-tab')}</span>
    </a>
  );
}
