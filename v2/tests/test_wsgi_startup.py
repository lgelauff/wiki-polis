"""The production factory checks configuration on import without loading CLI tools (#536)."""
import os
from pathlib import Path
import subprocess
import sys


def _run(script, *, debug=True):
    env = dict(PATH=os.environ.get('PATH', os.defpath), FLASK_DEBUG='1' if debug else '0',
               PYTHON_DOTENV_DISABLED='1', SECRET_KEY='0' * 40, DATABASE_URL='sqlite:///:memory:')
    return subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[2],
                          env=env, capture_output=True, text=True, timeout=30)


def test_web_startup_stays_eager_but_excludes_cli_and_unused_renderers():
    result = _run("""
import sys
import wsgi
assert 'alembic' not in sys.modules and 'flask_migrate' not in sys.modules
assert 'coolname' not in sys.modules and 'markdown_it' not in sys.modules
assert wsgi.app.test_client().get('/api/v1/session').status_code == 200
""")
    assert result.returncode == 0, result.stderr
    assert 'WSGI startup imports_ms=' in result.stderr and 'create_app_ms=' in result.stderr


def test_importing_only_the_factory_does_not_create_an_app_and_cli_keeps_migrations():
    result = _run("""
import sys
import os
os.chdir('v2')
sys.path.insert(0, '.')
import app
assert 'app' not in vars(app)
from app import app as default
assert default is app.app
assert 'migrate' in default.extensions
assert default.test_cli_runner().invoke(args=['db', 'heads']).exit_code == 0
""")
    assert result.returncode == 0, result.stderr


def test_wsgi_rejects_missing_production_configuration_before_serving():
    result = _run('import wsgi', debug=False)
    assert result.returncode != 0 and 'TRUSTED_HOSTS' in result.stderr
