"""Synthetic CPU and elapsed times for advisory draft comparisons (#694).

From v2, run `python -m tools.benchmark_draft_checks`. No application, data
files, network, or database. Rows arrive newest first as they do from SQL.
"""

from statistics import median
from time import perf_counter, process_time

from services import similar_statements as similar
from services import statement_checks

DRAFT = ('The council should fund weekly library visits for every school. ' * 5)[:280]


def candidates(size: int, close: bool):
    for tid in range(size, 0, -1):
        message = DRAFT[:-7] if close else 'Plant more trees on busy streets. '
        yield similar.Candidate(tid, f'{message}{tid:07d}')


def measure(operation, *, expect_match=None):
    times, cpu = [], []
    unexpected = 0
    for _ in range(3):
        start, work = perf_counter(), process_time()
        result = operation()
        cpu.append((process_time() - work) * 1000)
        times.append((perf_counter() - start) * 1000)
        if expect_match is not None and (result is not None) != expect_match:
            unexpected += 1
    warning = f'  unexpected result or timeout in {unexpected}/3 runs' if unexpected else ''
    return f'{median(cpu):8.2f} {median(times):8.2f}{warning}'


if __name__ == '__main__':
    checks = statement_checks.available('en')
    print('Case                        CPU ms  wall ms')
    print('Local checks, 100 drafts ', measure(
        lambda: [statement_checks.run(name, DRAFT, 'en') for _ in range(100) for name in checks],
    ))
    for size in (32, 2_000, 20_000):
        for close in (False, True):
            label = 'Near' if close else 'Unrelated'
            print(f'{label:<12}{size:6d} rows  ', measure(
                lambda: similar.closest(DRAFT, candidates(size, close), 0.8), expect_match=close,
            ))
