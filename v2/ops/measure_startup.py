"""Measure fresh local WSGI imports and first anonymous requests (#536)."""

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

# A separate interpreter per run keeps module caches out of the next measurement.
_MEASURE = """
from time import perf_counter, process_time
import json
cpu = process_time()
start = perf_counter()
from wsgi import app
loaded = perf_counter()
import_cpu = process_time() - cpu
client = app.test_client()
shell = client.get('/', follow_redirects=True)
opened = perf_counter()
session = client.get('/api/v1/session')
end = perf_counter()
if shell.status_code != 200 or session.status_code != 200:
    raise SystemExit('Build the SPA before measuring startup')
print(json.dumps([(loaded-start)*1000, import_cpu*1000, (opened-loaded)*1000, (end-opened)*1000]))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=5)
    options = parser.parse_args()
    if not 1 <= options.runs <= 100:
        parser.error('Choose 1 to 100 runs')
    if os.environ.get('TOOL_TOOLFORGE_API_URL') or Path('/run/secrets/wiki-polis').exists():
        parser.error('Use a local development checkout without Toolforge secrets')
    env = dict(PATH=os.environ.get('PATH', os.defpath), FLASK_DEBUG='1',
               PYTHON_DOTENV_DISABLED='1', SECRET_KEY='0' * 40, DATABASE_URL='sqlite:///:memory:')
    samples = []
    for _ in range(options.runs):
        measurement = subprocess.run(
            [sys.executable, '-c', _MEASURE], cwd=Path(__file__).resolve().parents[2],
            env=env, stdout=subprocess.PIPE, text=True, timeout=60, check=True,
        )
        samples.append(json.loads(measurement.stdout))
    print(f'Local SQLite, median of {options.runs} fresh processes (ms)')
    for step, values in zip(('WSGI ready', 'WSGI CPU', 'First Flask client + shell', 'Session'), zip(*samples)):
        print(f'{step:30} {statistics.median(values):8.1f}')


if __name__ == '__main__':
    main()
