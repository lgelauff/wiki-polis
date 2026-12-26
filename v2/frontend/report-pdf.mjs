/** Private Vite SSR entry. Input is a public version and server-validated catalogue on stdin. */
import {readFileSync} from 'node:fs';
import css from './report-pdf.css?raw';

// The shared API client expects a browser origin at import. No request is permitted.
globalThis.location = new URL('https://example.invalid/');
globalThis.fetch = () => { throw new Error('Offline report'); };
const {renderPublication} = await import('./src/features/legacy/report-publication');
process.stdout.write(renderPublication(JSON.parse(readFileSync(0, 'utf8')), css));
