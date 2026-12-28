import {useState} from 'react';
import {useMutation} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {exportConfiguration} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {saveFile} from '../../save-file';

type Config = components['schemas']['RoundConfiguration'];
type Catalog = components['schemas']['AdminCatalog'];

export function ExportConfiguration({conversationId}: {conversationId: number}) {
  const msg = useMessage();
  const download = useMutation({
    mutationFn: () => exportConfiguration(conversationId),
    onSuccess: (config) => saveFile(
      new Blob([JSON.stringify(config, null, 2)], {type: 'application/json'}),
      config.slug + '-configuration.json',
    ),
  });
  return <>
    <button type="button" className="admin-button" disabled={download.isPending}
      onClick={() => download.mutate()}>{msg('admin-config-export')}</button>
    <p className="settings-hint">{msg('admin-config-help')}</p>
    {download.isError && <p role="alert">{msg(download.error instanceof ApiContractError
      && download.error.code === 'incompatible_configuration' ? 'admin-config-limit' : 'adminconv-command-failed')}</p>}
  </>;
}

function exactKeys(value: unknown, keys: string[]): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

// Validate before populating the form. Imported JSON must never set access, roles, or a
// voting service id. The server independently checks the complete creation request.
export function isConfiguration(value: unknown, catalog: Catalog): value is Config {
  const fields = ['slug', 'title', 'introMarkdown', 'outroMarkdown', 'homeLanguage', 'homeWiki', 'phaseRoute'];
  if (!exactKeys(value, [...fields, 'argumentTarget', 'round'])
    || !fields.every((field) => typeof value[field] === 'string')
    || !catalog.phaseRoutes.some(({key}) => key === value.phaseRoute)
    || !catalog.wikiOptions?.some(({id}) => id === value.homeWiki)) return false;
  const {round, argumentTarget} = value;
  return (argumentTarget === null || (typeof argumentTarget === 'number' && Number.isInteger(argumentTarget)
      && argumentTarget > 0 && argumentTarget <= 1000))
    && exactKeys(round, ['shortTitle', 'version', 'seedStatements', 'recommendationTier'])
    && round.version === 1 && typeof round.shortTitle === 'string' && Array.from(round.shortTitle).length <= 40
    && typeof round.recommendationTier === 'string' && ['simple', 'medium', 'complex'].includes(round.recommendationTier)
    && Array.isArray(round.seedStatements) && round.seedStatements.length <= 200
    && round.seedStatements.every((row) => exactKeys(row, ['text', 'meta'])
      && typeof row.text === 'string' && row.text.trim() !== '' && typeof row.meta === 'boolean');
}

export function ImportConfiguration({catalog, onLoad}: {catalog: Catalog; onLoad: (config: Config) => void}) {
  const msg = useMessage();
  const [error, setError] = useState('');
  async function load(file: File) {
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error();
      const value: unknown = JSON.parse(await file.text());
      if (!isConfiguration(value, catalog)) throw new Error();
      if (value.round.seedStatements.length && catalog.creation.mode !== 'managed') {
        setError(msg('admin-config-manual'));
        return;
      }
      onLoad(value);
    } catch {
      setError(msg('admin-config-invalid'));
    }
  }
  return <>
    <label className="admin-field">{msg('admin-config-import')}
      <input type="file" accept=".json,application/json" onChange={(event) => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (file) void load(file);
      }} />
    </label>
    {error && <p role="alert">{error}</p>}
  </>;
}
