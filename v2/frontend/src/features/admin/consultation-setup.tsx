import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';

export type Setup = Partial<Pick<components['schemas']['AdminConversationCreateRequest'],
  'homeLanguage' | 'homeWiki' | 'argumentTarget'>>;

export function setupFields({homeWiki, homeLanguage, argumentTarget}: Setup): Setup {
  return {
    ...(homeWiki !== undefined && {homeWiki}),
    ...(homeLanguage !== undefined && {homeLanguage}),
    ...(argumentTarget !== undefined && {argumentTarget}),
  };
}

type Options = components['schemas']['AdminCatalog']['wikiOptions'];

export function ConsultationSetup({options, value, onChange, disabled, wikiLocked}: {
  options: Options;
  value: Setup;
  onChange: (changes: Setup) => void;
  disabled?: boolean;
  wikiLocked?: boolean;
}) {
  const msg = useMessage();
  if (!options) return null;
  const approved = options.find((option) => option.id === value.homeWiki)?.approved;
  return <>
    <label className="admin-field">{msg('admin-home-wiki')}
      <select required disabled={disabled || wikiLocked} value={value.homeWiki}
        onChange={(event) => onChange({homeWiki: event.target.value})}>
        {options.map(({id}) => <option key={id} value={id}>{id}</option>)}
      </select>
    </label>
    <p className="settings-hint" role="status">{msg(approved ? 'admin-wiki-approved' : 'admin-wiki-unapproved')}</p>
    {wikiLocked && <p className="settings-hint">{msg('admin-wiki-locked')}</p>}
    <label className="admin-field">{msg('admin-home-language')}
      <input required disabled={disabled} maxLength={10} pattern="[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*"
        value={value.homeLanguage ?? ''} onChange={(event) => onChange({homeLanguage: event.target.value})} />
    </label>
    <p className="settings-hint">{msg('admin-home-language-help')}</p>
    <label className="admin-field">{msg('admin-argument-target')}
      <input type="number" disabled={disabled} min={1} max={1000} value={value.argumentTarget ?? ''}
        onChange={({target}) => onChange({argumentTarget: target.value === '' ? null : target.valueAsNumber})} />
    </label>
    <p className="settings-hint">{msg('admin-argument-target-help')}</p>
  </>;
}
