import {renderToStaticMarkup} from 'react-dom/server';
import type {components} from '../../api/schema';
import {createMessage, MessageCatalogue, textDirection} from '../../i18n/messages';
import {formatDateTime} from '../../i18n/dates';
import {InternalLink} from '../../internal-link';
import {ReportDocument} from './final-report-page';

type Publication = {
  report: components['schemas']['ResultsReport'];
  locale: string;
  catalogue: Record<string, string>;
  builtAt: string;
  online: string;
};

/** Server-only template for the public copy. React escapes report text. The print
 *  stylesheet ships with this entry, never in the JSON supplied by a reader. */
export function renderPublication({report, locale, catalogue, builtAt, online}: Publication, css: string) {
  const msg = createMessage(locale, catalogue);
  const html = renderToStaticMarkup(<html lang={locale} dir={textDirection(locale)}>
    <head>
      <meta charSet="utf-8" />
      <title>{report.title}</title>
      <style>{css}</style>
    </head>
    <body><main>
      <p className="source"><InternalLink href={online}>{msg('report-pdf-online')}</InternalLink>
        {' · '}<time dateTime={builtAt}>{formatDateTime(locale, builtAt)}</time></p>
      <MessageCatalogue msg={msg} locale={locale}>
        {'lowerMinimums' in report.dataAvailability && report.dataAvailability.lowerMinimums != null &&
          <p role="note"><strong>{msg('report-pdf-test-minimums')}</strong></p>}
        <ReportDocument report={report} printOnly />
      </MessageCatalogue>
    </main></body>
  </html>);
  // The static document has no JS. Expand every disclosure including nested ones.
  return '<!doctype html>' + html.replaceAll(/<details(?=[ >])/g, '<details open');
}
