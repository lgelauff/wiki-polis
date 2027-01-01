# Check WeasyPrint on Toolforge

> **Operational · not live yet.** The [probe](../tools/pdf_preflight.py) for
> [#766](https://github.com/lgelauff/wiki-polis/issues/766) has run locally.
> Toolforge compatibility remains unverified.

Use the staging tool first. The script accepts only its built-in synthetic example.
It does not load the app, a report, a database or reader data. The install step
needs package access. Rendering uses local system fonts and refuses every URL
scheme, including file and data URLs. The external link is an annotation only.

## Run in the staging image

From a Toolforge bastion, enter the tool account and check the image. Use a
reviewed copy of the script. These commands assume that copy is already under
`~/wiki-polis/v2/tools/`. If necessary, place just the script in a private
directory and adjust the path. Leave the serving checkout and venv alone.

```bash
become wiki-polis-dev
whoami  # expect tools.wiki-polis-dev
toolforge webservice python3.13 shell
```

Inside the shell, use a temporary venv. The sample stays in memory by default.

```bash
(
  set -eu
  umask 077
  probe="$HOME/wiki-polis/v2/tools/pdf_preflight.py"
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  python3 -m venv "$work/venv"
  "$work/venv/bin/python" -m pip install --no-cache-dir -r "$HOME/wiki-polis/v2/requirements-report-pdf.txt"
  "$work/venv/bin/python" -I "$probe"
)
```

To inspect the sample, run the last Python command with `--save-sample` in a
private directory outside the web root, before leaving the subshell. It creates
a new owner-only file and prints its path. Transfer only that synthetic file
for inspection, then remove it. Exit the webservice shell after the check.

### One-off job fallback

If the webservice image fails or has insufficient headroom, test a separate job.
For [jobs-based services](../ops/webservice-jobs.md), use this path to check the
actual image. Check `toolforge jobs images`, quota and available job names first.
The same image may lack the same native libraries. In that case select a reviewed
job image providing Pango, HarfBuzz and appropriate fonts, and repeat the check.

On the staging tool account, save the parenthesized shell block above as
`~/pdf-preflight-job.sh` (private, mode 600). Run from the tool home.

```bash
toolforge jobs run pdf-preflight --image python3.13 --mount all \
  --command 'bash ./pdf-preflight-job.sh' --retry 0 --wait 600
toolforge jobs logs pdf-preflight
```

Check the job's exit status and log before removing the temporary script. A
timeout alone leaves the result unknown. Do not start or restart a webservice.

## Record the result

- Record image, revision, Python, WeasyPrint and pypdf versions, elapsed time,
  peak memory if available, byte count and any native library or font warnings.
  A nonzero exit or missing `PASS` blocks adoption in that environment.
- Check that both pages are readable, Dutch accents and Greek letters survive,
  Arabic joins correctly right to left, and the summary link opens page two.
  Inspect the source link destination without opening it. The script checks
  extracted text, language, heading and paragraph tags and link destinations.
  A pass does not certify PDF accessibility. Check reading order with a screen
  reader and validate the eventual output with an accessibility checker.
- Before enabling real rendering, separately test representative long synthetic
  reports for page breaks, print parity, font coverage, latency and memory limits.
  Keep the browser print option available during evaluation.

## Stored publication PDFs (not live yet)

The publication renderer uses the same React report sections as the HTML file.
It takes the public snapshot only, opens all disclosures and uses the table in
place of the interactive support plot. The heading links to that exact anonymous
version. It uses the consultation language with English fallback. The PDF
contains neither participant answers nor organizer-only counts. HTML downloads
and browser printing stay available with or without a stored PDF.

### Verify the complete path

After the installation check above, use a checkout with the usual test dependencies
and a private renderer venv containing the same two pinned packages. The worker
also needs Node 22 or later. Run from `v2` with the test database configuration
from [the local guide](../guide_local-dev.md). This uses synthetic reports only.

```bash
(cd frontend && npm run build:report-pdf)
REPORT_PDF_TEST_PYTHON="$HOME/pdf-venv/bin/python" \
  .venv/bin/python -m pytest -q tests/test_report_pdf.py
```

Check that the real renderer test runs without a skip. CI performs this check
in a separate Python environment. The production frontend build also compiles
the offline report template, so the deploy job updates both together. The bundle is
under `frontend/dist/report/`, outside the public web root. Build it from the
same revision as the app when rebuilding it separately. It uses the frontend's
installed runtime packages. Keep those, the bundle and both executables readable
to the rendering process. Verify the configured HTTPS `OAUTH_REDIRECT_URI`
origin, available fonts, database packet size, and resource limits before enabling
the feature. Rendering has a 60-second timeout and a 12 MiB output limit.

### Operating modes and recovery

To run `job` mode on Toolforge, follow [the job guide](guide_report-pdf-job.md).

Apply migrations through `dfc92a465b81` before enabling. Use `REPORT_PDF_PYTHON` for the
absolute path to the isolated Python executable and `REPORT_PDF_NODE` for the
Node executable if it is outside PATH. No change to the app venv is needed.

| `REPORT_PDF_MODE` | Behaviour |
| --- | --- |
| `off` (default) | No generation or links. Stored files stay in the database. |
| `inline` | After committing each version, generate the public file once. Allow for the extra request time. |
| `job` | Publish immediately. Run the command below periodically in the approved worker image. |

Either enabled mode serves completed files. A rendering failure leaves the
report published and the PDF link absent. The log identifies the version and
error class. Check the bundle, executables and installation probe before retrying.
From `v2` in the configured application environment, fill missing files in batches
or select one version by its numeric ID.

```bash
flask --app app render-report-pdfs --limit 10
flask --app app render-report-pdfs --version 42
```

The command exits nonzero and lists failed IDs if a render fails. It never
rebuilds the report, changes its date or overwrites a file. Batches try missing versions in
publication order, then retry failed ones, six hours after their last attempt at the
earliest; `--version` retries at once. The worker records each attempt just before rendering,
so an overlapping run leaves that version alone. Withdrawn versions get no file, and a run
during maintenance mode does nothing. Each download checks publication, consultation, version
and moderation compatibility. Changing the mode to `off` withdraws links and
downloads without deleting files. Downgrading the migration drops the files.
