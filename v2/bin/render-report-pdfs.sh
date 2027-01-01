#!/bin/bash
# Toolforge job in the image of ../ops/report-pdf-image: make the missing PDFs of published
# reports, or with --check only test the image. See ../docs/guide_report-pdf-job.md.
# Python, Node, Pango and WeasyPrint come from the image. The app's own packages come from
# the web service's venv, so both run the same versions; its python is not in this image.
set -euo pipefail
cd "$TOOL_DATA_DIR/wiki-polis/v2"      # HOME is another folder in such an image
export FONTCONFIG_FILE="$PWD/ops/report-pdf-fonts.conf"
if [[ "${1:-}" == --check ]]; then
  node --version
  echo "fonts: $(fc-list | wc -l), of which Noto: $(fc-list | grep -c Noto || true)"
  exec python3 -I tools/pdf_preflight.py
fi
packages="$TOOL_DATA_DIR/www/python/venv/lib/python$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')/site-packages"
if [[ ! -d "$packages" ]]; then
  echo "The web service's venv has another Python version than this image: no $packages" >&2
  exit 1
fi
PYTHONPATH="$packages" exec python3 -m flask --app app render-report-pdfs "$@"
