"""The optional #766 probe must fail clearly without adding renderer dependencies to CI."""

from pathlib import Path
import subprocess
import sys

PROBE = Path(__file__).resolve().parents[1] / 'tools' / 'pdf_preflight.py'


def _run_without_packages(tmp_path, *args):
    return subprocess.run([sys.executable, '-I', '-S', str(PROBE), *args],
                          cwd=tmp_path, capture_output=True, text=True, timeout=10)


def test_missing_renderer_gives_setup_instructions_and_writes_nothing(tmp_path):
    result = _run_without_packages(tmp_path, '--save-sample')
    assert result.returncode == 1
    assert 'Install WeasyPrint and pypdf' in result.stderr
    assert 'docs/guide_pdf-preflight.md' in result.stderr
    assert 'Traceback' not in result.stderr
    assert not list(tmp_path.iterdir())


def test_preflight_has_no_input_document_argument(tmp_path):
    result = _run_without_packages(tmp_path, 'report.html')
    assert result.returncode == 2
    assert 'unrecognized arguments' in result.stderr
