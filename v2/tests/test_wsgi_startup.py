"""The production factory checks configuration on import without loading CLI tools (#536)."""
import os
from pathlib import Path
import subprocess
import sys


def _run(script, *, debug=True, database='sqlite:///:memory:'):
    env = dict(PATH=os.environ.get('PATH', os.defpath), FLASK_DEBUG='1' if debug else '0',
               PYTHON_DOTENV_DISABLED='1', SECRET_KEY='0' * 40, DATABASE_URL=database)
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


def test_toolforge_webservice_finds_the_app_in_the_module_dict():
    """uWSGI loads v2/app.py by path and looks ``app`` up in the module's dict, so a lazy
    module attribute alone leaves the site answering 500 to every request."""
    result = _run("""
import importlib.util, os, sys
os.chdir('v2')
sys.path.insert(0, '.')
spec = importlib.util.spec_from_file_location('uwsgi_file_app', 'app.py')
module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
app = vars(module)['app']
assert app.test_client().get('/api/v1/session').status_code == 200
assert 'flask_migrate' not in sys.modules
""")
    assert result.returncode == 0, result.stderr


def test_forked_workers_do_not_inherit_a_database_connection(tmp_path):
    """uWSGI forks after loading the app. Startup itself must have used the database (the
    session table exists), and each worker must open a connection of its own."""
    result = _run("""
import os
import wsgi
from sqlalchemy import event
from db import db

opened_by = []
with wsgi.app.app_context():
    idle = db.engine.pool.checkedin()
    event.listen(db.engine, 'connect', lambda *_: opened_by.append(os.getpid()))

def worker():
    pid = os.fork()
    if pid == 0:
        with wsgi.app.app_context(), db.engine.connect() as connection:
            assert connection.exec_driver_sql('SELECT count(*) FROM sessions').scalar() == 0
        os._exit(0 if opened_by == [os.getpid()] else 1)
    return os.waitpid(pid, 0)[1]

shared = [worker(), worker()]
assert (idle, shared) == (0, [0, 0]), (idle, shared)
""", database=f'sqlite:///{tmp_path}/web.db')
    assert result.returncode == 0, result.stderr
