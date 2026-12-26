"""Offline WeasyPrint installation check for #766. See docs/guide_pdf-preflight.md."""

import argparse
from io import BytesIO
from platform import python_version
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter

SOURCE = 'https://example.invalid/report'
SAMPLE = f"""<!doctype html>
<html lang="en">
<title>Synthetic report</title>
<h1>Report</h1>
<p lang="nl">Eén café</p>
<p lang="el">Καλημέρα</p>
<p lang="ar" dir="rtl">مرحبا بالعالم</p>
<a href="#summary">Read the summary</a>
<h2 id="summary" style="break-before: page">Summary</h2>
<a href="{SOURCE}">Source</a>
</html>"""


def check_pdf(reader):
    """Check the bytes a reader receives, including the actual link destinations."""
    if len(reader.pages) != 2:
        raise ValueError('Expected two pages')
    first, second = reader.pages
    text = first.extract_text()
    for phrase in ('Eén café', 'Καλημέρα', 'مرحبا بالعالم'):
        if phrase not in text:
            raise ValueError(f'Could not recover {phrase!r}. Check fonts and text shaping.')

    root = reader.root_object
    if root['/Lang'] != 'en' or root['/MarkInfo']['/Marked'].value is not True:
        raise ValueError('Expected a tagged English document')
    document = root['/StructTreeRoot']['/K'][0].get_object()
    roles = {child.get_object()['/S'] for child in document['/K']}
    if not {'/H1', '/H2', '/P'} <= roles:
        raise ValueError('Missing heading or paragraph tags')

    def link(page):
        [annotation] = page.annotations or []
        item = annotation.get_object()
        if item['/Subtype'] != '/Link' or '/StructParent' not in item:
            raise ValueError('Expected a tagged link on each page')
        return item

    destination = reader.named_destinations[link(first)['/Dest']]
    if reader.get_destination_page_number(destination) != 1:
        raise ValueError('Summary link does not lead to page two')
    action = link(second)['/A']
    if action['/S'] != '/URI' or action['/URI'] != SOURCE:
        raise ValueError('Unexpected source link')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--save-sample', action='store_true',
                        help='Keep a private copy of the checked sample in the current directory.')
    args = parser.parse_args()
    start = perf_counter()
    try:
        import pypdf
        import weasyprint
        from weasyprint import HTML, URLFetcher
        from weasyprint.urls import FatalURLFetchingError
    except (ImportError, OSError) as exc:
        sys.exit(f'PDF preflight unavailable ({exc}). Install WeasyPrint and pypdf in a '
                 'temporary environment and check Pango. See docs/guide_pdf-preflight.md.')

    print(f'Python {python_version()}, WeasyPrint {weasyprint.__version__}, pypdf {pypdf.__version__}')
    try:
        # Even file: and data: resources must fail. Ordinary hyperlinks need no fetch.
        offline = URLFetcher(allowed_protocols=(), fail_on_errors=True)
        pdf = HTML(string=SAMPLE, url_fetcher=offline).write_pdf(pdf_tags=True)
        check_pdf(pypdf.PdfReader(BytesIO(pdf), strict=True))
        if args.save_sample:
            with NamedTemporaryFile(dir='.', prefix='preflight-', suffix='.pdf', delete=False) as out:
                out.write(pdf)
            print(f'Synthetic sample saved to {out.name}')
    except (Exception, FatalURLFetchingError) as exc:
        sys.exit(f'PDF preflight failed ({type(exc).__name__}): {exc}')
    print(f'PASS: {len(pdf)} bytes, two pages, multilingual text, tags and links '
          f'({perf_counter() - start:.2f} s including imports)')


if __name__ == '__main__':
    main()
