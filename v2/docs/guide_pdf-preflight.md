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
  "$work/venv/bin/python" -m pip install --no-cache-dir weasyprint==69.0 pypdf==6.21.4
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

## Boundaries for future storage

Build once at publication or regeneration from the immutable **public** version
with a trusted template. Exclude reader answers, pseudonyms, reveal state,
private counts, organizer-only tables, session links, tokens and page chrome.
Keep URL loading disabled and escape report text. Store the completed PDF
privately against the consultation and version together. Check publication and
access on each download. Preserve earlier files and dates, and keep failed
renders unavailable until retried. This probe changes no serving or storage code.
