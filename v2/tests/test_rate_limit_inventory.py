"""docs/ref_rate-limits.md lists every /api/v1 route, and its Limit cells match the code.

The limiter is opt-in (``default_limits=[]``), so a route without a decorator is
unlimited, and nothing else tells "deliberately open" apart from "nobody decided"
(#350). The inventory makes that a written decision per route. This guard keeps it
from going stale:

  * every method + path under /api/v1 in ``app.url_map`` has exactly one row, and
    every row names a route that exists;
  * a route with a decorated limit has ``limit: <value>`` with the same value;
  * a route without one has ``no limit, because <reason>``.

The reasons themselves are prose and are not checked.

The decorated limits are read from Flask-Limiter's limit manager
(``limit_manager.decorated_limits``, keyed by the view's qualified name), the same
lookup the limiter does per request. That is library-internal API: if an upgrade
moves it, this test errors rather than passing quietly.
"""
import re
from pathlib import Path

import pytest
from flask_limiter.util import get_qualified_name
from limits import parse_many

from app import limiter

DOC = Path(__file__).resolve().parents[1] / 'docs' / 'ref_rate-limits.md'

ROW = re.compile(
    r'^\| (GET|POST|PUT|PATCH|DELETE) \| `(/api/v1[^`]*)` \| ([^|]+?) \|',
    re.MULTILINE,
)
LIMITED = 'limit: '
UNLIMITED = 'no limit, because '

# A floor, not an exact count: it catches a parse that collapsed to nothing.
MIN_ROWS = 60


def _doc_rows() -> list[tuple[str, str, str]]:
    return [(m.group(1), m.group(2), m.group(3).strip())
            for m in ROW.finditer(DOC.read_text(encoding='utf-8'))]


def _route_limits(app) -> dict[tuple[str, str], set]:
    """(method, rule) -> the set of limits decorated on its view."""
    routes = {}
    with app.test_request_context():
        for rule in app.url_map.iter_rules():
            if not rule.rule.startswith('/api/v1'):
                continue
            view = app.view_functions[rule.endpoint]
            limits = {
                item.limit
                for item in limiter.limit_manager.decorated_limits(get_qualified_name(view))
            }
            for method in rule.methods - {'HEAD', 'OPTIONS'}:
                routes[(method, rule.rule)] = limits
    return routes


def test_the_inventory_parse_is_not_silently_empty():
    assert len(_doc_rows()) >= MIN_ROWS


def test_each_route_has_one_row(app):
    rows = _doc_rows()
    keys = [(method, path) for method, path, _ in rows]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    assert not duplicates, f'listed more than once: {duplicates}'

    routes = set(_route_limits(app))
    missing = sorted(routes - set(keys))
    stale = sorted(set(keys) - routes)
    assert not missing, f'add a row to {DOC.name} for: {missing}'
    assert not stale, f'{DOC.name} lists routes that do not exist: {stale}'


@pytest.mark.parametrize('method,path,cell', _doc_rows(), ids=lambda v: str(v)[:60])
def test_the_limit_cell_matches_the_code(app, method, path, cell):
    decorated = _route_limits(app).get((method, path))
    if decorated is None:
        pytest.fail(f'{method} {path} is not a route')  # reported in full above
    if decorated:
        assert cell.startswith(LIMITED), (
            f'{method} {path} is limited to {sorted(map(str, decorated))}; '
            f'its cell must read "{LIMITED}<value>"'
        )
        assert set(parse_many(cell[len(LIMITED):])) == decorated, (
            f'{method} {path}: the doc says {cell!r}, '
            f'the code says {sorted(map(str, decorated))}'
        )
    else:
        assert cell.startswith(UNLIMITED) and cell[len(UNLIMITED):].strip(), (
            f'{method} {path} has no limit; its cell must read "{UNLIMITED}<reason>"'
        )
