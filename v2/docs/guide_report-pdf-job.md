# The job that makes the PDFs of published reports

> **Class: operational. Not live yet, and not yet tried on Toolforge.** For
> [#766](https://github.com/lgelauff/wiki-polis/issues/766). Written on 2027-01-01 from the
> Toolforge documentation linked below.

A report gets its PDF soon after it is published or regenerated. Publishing only stores the
report. Every 15 minutes this job makes the PDFs that are missing. If it fails, the report
stays published and only the "Download PDF" link is absent.

Toolforge's `python3.13` image lacks the Pango library, so the job has an image of its own. The
web service does not change.

| Part | What it is |
| --- | --- |
| `ops/report-pdf-image/` | What goes into the image: Python 3.13, Node 22, WeasyPrint, Pango and fonts. No app code. |
| `bin/render-report-pdfs.sh` | What the job runs. It uses the checkout and the web service's installed packages, so a deploy updates it too. |
| `ops/report-pdf-job.yaml` | The job definition. Nothing loads it automatically. |

Do all steps on staging first.

## 1. Publish the image's folder as a branch

The build needs these files at the root of a public repository. The root of this one holds an
older app, so give the folder a branch of its own. On your own computer, in the repository:

```bash
git push origin "$(git subtree split --prefix v2/ops/report-pdf-image origin/main):refs/heads/report-pdf-image"
```

Repeat steps 1 to 3 only when that folder changes.

## 2. Build the image

On Toolforge, after deploying a revision that has this guide:

```bash
become wiki-polis-dev
toolforge build quota
toolforge build start --ref report-pdf-image --image-name report-pdf https://github.com/lgelauff/wiki-polis
toolforge jobs images | grep report-pdf
```

The last command shows the image's name. The steps below expect `tool-wiki-polis-dev/report-pdf:latest`.

## 3. Check the image

This uses a built-in example: no report, no database.

```bash
toolforge jobs run report-pdf-check --image tool-wiki-polis-dev/report-pdf:latest \
  --command check-report-pdf --mount all --mem 1Gi --wait 600
toolforge jobs logs report-pdf-check
```

Expect Node 22, a number of Noto fonts above 0, and a line that starts with `PASS`. Otherwise stop.

## 4. Make the first PDF by hand

```bash
toolforge envvars create REPORT_PDF_MODE job
toolforge jobs run report-pdf-once --image tool-wiki-polis-dev/report-pdf:latest \
  --command render-report-pdfs --mount all --mem 1Gi --wait 900
toolforge jobs logs report-pdf-once
```

It makes up to 10 PDFs, also for reports published earlier. Leave `REPORT_PDF_PYTHON` and
`REPORT_PDF_NODE` unset. Restart the web service, so that it shows the links, and look at a few
PDFs from the report pages.

## 5. Switch the job on

```bash
sed 's/TOOLNAME/wiki-polis-dev/' ~/wiki-polis/v2/ops/report-pdf-job.yaml > ~/report-pdf-job.yaml
toolforge jobs load ~/report-pdf-job.yaml
toolforge jobs show render-report-pdfs
```

Regenerate a synthetic report and check that its PDF link appears within about 15 minutes. Then
repeat steps 2 to 5 on production, with that tool's name.

A deploy does not touch this job: `toolforge jobs load` changes only the jobs named in its file.

## When something is wrong

- **Switch off:** `toolforge jobs delete render-report-pdfs`. To hide the links too, run
  `toolforge envvars create REPORT_PDF_MODE off` and restart the web service. Stored PDFs stay in
  the database.
- **A failure mail** names the version. The job tries it again after six hours. To retry
  at once after fixing the cause, run step 4's second command with
  `--command "sh -c 'bash \$TOOL_DATA_DIR/wiki-polis/v2/bin/render-report-pdfs.sh --version 42'"`.
- **One mail during a deploy with a migration** can be harmless: the code is briefly newer than the
  database. The next run catches up.
- **"another Python version":** the web service moved to another Python. Change
  `.python-version` in the image's folder and repeat steps 1 to 3.

## Sources, and what is not verified

From the documentation (read 2027-01-01):

- [Building container images](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Building_container_images):
  `project.toml` for Ubuntu 24.04 packages, `package.json` to add Node to Python, `Procfile` entries
  as job commands, `TOOL_DATA_DIR`, `--mount=all`, `--ref`.
- [Running jobs](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Running_jobs), and the source of
  the [jobs](https://gitlab.wikimedia.org/repos/cloud/toolforge/jobs-cli) and
  [builds](https://gitlab.wikimedia.org/repos/cloud/toolforge/builds-cli) commands: `load`, `mount` and
  `timeout` in the job file, `--image-name`.
- [Heroku's package buildpack](https://github.com/heroku/buildpacks-deb-packages): it sets
  `LD_LIBRARY_PATH` when the image runs.
- [WeasyPrint](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html): the Ubuntu packages.

Not verified, because nothing was built:

- that the image builds within the tool's quota, and its name after `--image-name`;
- that the app runs in it with the web service's installed packages;
- where the fonts end up (`/layers/heroku_deb-packages/packages`, used in
  `ops/report-pdf-fonts.conf`; step 3 shows it);
- memory use and time for a long report.
