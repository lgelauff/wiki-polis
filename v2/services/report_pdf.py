"""One-way publication pipeline (#730, #766), separate from the download path.

Only public JSON goes to the offline React template. No browser, submitted HTML,
authenticated request, database configuration or live report reads in either child.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

_TEMPLATE = Path(__file__).resolve().parents[1] / 'frontend/dist/report/report-pdf.js'
_MAX_BYTES = 12 * 1024 * 1024  # Headroom under MEDIUMBLOB and the database packet limit.


def _check_audience(report):
    """Fail closed if a privileged or personalized copy ever reaches the renderer."""
    if (report['publication'] != 'final' or report.get('notPublished') or not report['closedAt']
            or any(report['viewer'].values()) or report['dataAvailability']['personalLens']
            or report['moderation']['excludedParticipants'] != 0
            or report['moderation']['excludedStatements'] is not None
            or report['opinionGroups'] or 'matchedRounds' in report['participation']
            or {'metaStatements', 'metaStatementsByGroup', 'answerPairs',
                'statementFamilies', 'initialOpinionGroups'} & report.keys()):
        raise ValueError('Expected the anonymous public version')
    for item in report['statements']:
        if ('arguments' in item or any(item.get(field) is not None for field in (
                'viewerChoice', 'viewerGroupChoice', 'viewerMatchesGroup', 'personalDelta',
                'viewerSubmitted', 'viewerArguments'))
                or any((item.get(key) or {}).get('counts') is not None
                       for key in ('initial', 'informed'))):
            raise ValueError('Expected public statement fields')


def render(report, *, built_at, online, locale, catalogue, python, node):
    """Use a separate, optional Python environment. Never pass a request's environment."""
    _check_audience(report)
    payload = {'report': report, 'builtAt': built_at, 'online': online,
               'locale': locale, 'catalogue': catalogue}
    result = subprocess.run(
        [python, '-I', str(Path(__file__).resolve()), node],
        input=json.dumps(payload).encode(), stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=True, timeout=60,
        # The job image (ops/report-pdf-image) keeps Pango and fonts outside the system folders.
        env={'NODE_ENV': 'production', 'TZ': 'UTC', 'PATH': os.environ.get('PATH', os.defpath),
             **{name: os.environ[name] for name in ('LD_LIBRARY_PATH', 'FONTCONFIG_FILE')
                if name in os.environ}},
    )
    pdf = result.stdout
    if not pdf.startswith(b'%PDF-') or not pdf.rstrip().endswith(b'%%EOF') or len(pdf) > _MAX_BYTES:
        raise ValueError('Invalid or oversized report PDF')
    return pdf


def _worker():
    # These imports must stay out of the webservice.
    from io import BytesIO
    from pypdf import PdfReader
    from weasyprint import HTML, URLFetcher

    data = sys.stdin.buffer.read()
    payload = json.loads(data)
    html = subprocess.run([sys.argv[1], str(_TEMPLATE)], input=data, stdout=subprocess.PIPE,
                          timeout=15, check=True).stdout.decode()
    offline = URLFetcher(allowed_protocols=(), fail_on_errors=True)
    pdf = HTML(string=html, url_fetcher=offline).write_pdf(pdf_tags=True)
    if len(pdf) > _MAX_BYTES:
        raise ValueError('Report exceeds storage limit')
    reader = PdfReader(BytesIO(pdf), strict=True)
    root = reader.root_object
    if (not root['/MarkInfo']['/Marked'].value or not root['/StructTreeRoot']['/K']
            or root['/Lang'] != payload['locale']):
        raise ValueError('Missing PDF accessibility information')
    links = [item.get_object() for page in reader.pages for item in page.annotations or []]
    if not any(item.get('/A', {}).get('/URI') == payload['online'] for item in links):
        raise ValueError('Missing HTML link')
    if 'report-how-to-read' not in reader.named_destinations or not any(
            item.get('/Dest') == 'report-how-to-read' for item in links):
        raise ValueError('Missing contents link')
    sys.stdout.buffer.write(pdf)


if __name__ == '__main__':
    _worker()
