"""Static safety checks for the Toolforge deploy entry point."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


DEPLOY_SCRIPT = Path(__file__).resolve().parents[2] / 'deploy.sh'


def test_deploy_script_is_valid_bash_and_documents_revision_pinning():
    subprocess.run(['bash', '-n', str(DEPLOY_SCRIPT)], check=True)
    help_result = subprocess.run(
        ['bash', str(DEPLOY_SCRIPT), '--help'],
        check=True,
        capture_output=True,
        text=True,
    )

    assert '--pr NUMBER' in help_result.stdout
    assert '--expect SHA' in help_result.stdout


def test_deploy_script_prunes_refs_and_has_no_obsolete_component_warning():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')

    assert 'git fetch --prune origin' in source
    assert 'refs/pull/$PULL_REQUEST/head' in source
    assert 'particiapp-web-components.js' not in source


def test_deploy_script_gives_the_spa_build_pod_enough_memory():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    assert 'run_deploy_job build node22 --mem 2Gi' in source


def test_deploy_script_restarts_itself_once_when_the_checkout_changed_it():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    assert 'SELF_HASH_BEFORE=$(git hash-object "$SELF_PATH")' in source
    assert 'DEPLOY_REEXEC=1 exec bash "$SELF_PATH"' in source
    assert '[ -z "${DEPLOY_REEXEC:-}" ]' in source
    assert 'REEXEC_ARGS+=(--expect "$TARGET_REV")' in source


def test_deploy_script_restores_only_the_generated_schema_before_checkout():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    assert 'GENERATED_FILES="v2/frontend/src/api/schema.ts"' in source
    assert 'git checkout -- "$path"' in source
    assert source.index('git checkout -- "$path"') < source.index('git checkout --detach')
    assert 'reset --hard' not in source
    assert 'checkout -f' not in source


def _run_deploy_with_account(tmp_path, account, *, allow_unknown=None):
    home = tmp_path / 'home'
    (home / 'wiki-polis').mkdir(parents=True)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    log = tmp_path / 'commands.log'

    def executable(name, content):
        path = bin_dir / name
        path.write_text(content, encoding='utf-8')
        path.chmod(0o755)

    executable('whoami', f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(account)}\n")
    executable('toolforge', '#!/bin/sh\n')
    executable(
        'git',
        '#!/bin/sh\nprintf "git %s\\n" "$*" >> "$DEPLOY_TEST_LOG"\nexit 91\n',
    )

    env = os.environ.copy()
    env.update({
        'HOME': str(home),
        'PATH': f"{bin_dir}:{env.get('PATH', '')}",
        'DEPLOY_TEST_LOG': str(log),
    })
    env.pop('ALLOW_UNKNOWN_TOOL', None)
    if allow_unknown is not None:
        env['ALLOW_UNKNOWN_TOOL'] = allow_unknown

    result = subprocess.run(
        ['bash', str(DEPLOY_SCRIPT), 'main'],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, log


def test_deploy_rejects_an_unknown_tool_account_before_git_fetch(tmp_path):
    result, log = _run_deploy_with_account(tmp_path, 'tools.unexpected')

    assert result.returncode == 1
    assert (
        "deploy.sh: active account is 'tools.unexpected', not a known wiki-polis tool. "
        "You are probably in the wrong 'become' context. Aborting."
    ) in result.stderr
    assert not log.exists()


@pytest.mark.parametrize('account', ['tools.wiki-polis', 'tools.wiki-polis-dev', 'tools.proto'])
def test_deploy_allows_the_known_tool_accounts(tmp_path, account):
    result, log = _run_deploy_with_account(tmp_path, account)

    assert result.returncode == 91
    assert log.read_text(encoding='utf-8') == 'git fetch --prune origin\n'


def test_deploy_requires_exact_override_for_an_unknown_tool_account(tmp_path):
    result, log = _run_deploy_with_account(
        tmp_path, 'tools.new-environment', allow_unknown='true',
    )

    assert result.returncode == 1
    assert 'tools.new-environment' in result.stderr
    assert not log.exists()


def test_deploy_allows_an_unknown_tool_account_with_explicit_override(tmp_path):
    result, log = _run_deploy_with_account(
        tmp_path, 'tools.new-environment', allow_unknown='1',
    )

    assert result.returncode == 91
    assert 'ALLOW_UNKNOWN_TOOL=1' in result.stderr
    assert log.read_text(encoding='utf-8') == 'git fetch --prune origin\n'


# --- #536 part a: skip pip and npm installs when the lock files are unchanged ---

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SPA_SCRIPT = REPO_ROOT / 'v2' / 'bin' / 'build-spa.sh'
DEPS_STAMP_SCRIPT = REPO_ROOT / 'v2' / 'ops' / 'deps-stamp.sh'


def _spa_layout(tmp_path):
    """A tmp copy of build-spa.sh with a fake npm and node first on PATH."""
    root = tmp_path / 'repo'
    (root / 'v2' / 'bin').mkdir(parents=True)
    (root / 'v2' / 'ops').mkdir(parents=True)
    frontend = root / 'v2' / 'frontend'
    frontend.mkdir(parents=True)
    script = root / 'v2' / 'bin' / 'build-spa.sh'
    script.write_text(BUILD_SPA_SCRIPT.read_text(encoding='utf-8'), encoding='utf-8')
    (root / 'v2' / 'ops' / 'deps-stamp.sh').write_text(
        DEPS_STAMP_SCRIPT.read_text(encoding='utf-8'), encoding='utf-8',
    )
    (frontend / 'package.json').write_text('{"name": "spa"}\n', encoding='utf-8')
    (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3}\n', encoding='utf-8')

    bin_dir = tmp_path / 'fakebin'
    bin_dir.mkdir()
    log = tmp_path / 'npm.log'
    npm = bin_dir / 'npm'
    npm.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$*" >> "$NPM_TEST_LOG"\n'
        # A failing npm ci gives up before it removes node_modules.
        'if [ "$1" = ci ] && [ -n "$FAKE_NPM_CI_FAIL" ]; then exit 1; fi\n'
        'if [ "$1" = ci ]; then rm -rf node_modules && mkdir node_modules; fi\n',
        encoding='utf-8',
    )
    npm.chmod(0o755)
    node = bin_dir / 'node'
    node.write_text('#!/bin/sh\nprintf "%s\\n" "$FAKE_NODE_VERSION"\n', encoding='utf-8')
    node.chmod(0o755)

    def run(node_version='v20.19.5', *, ci_fails=False):
        log.write_text('', encoding='utf-8')
        env = os.environ.copy()
        env.update({
            'PATH': f"{bin_dir}:{env.get('PATH', '')}",
            'NPM_TEST_LOG': str(log),
            'FAKE_NODE_VERSION': node_version,
            'FAKE_NPM_CI_FAIL': '1' if ci_fails else '',
        })
        result = subprocess.run(['bash', str(script)], env=env, cwd=tmp_path,
                                capture_output=True, text=True)
        if ci_fails:
            assert result.returncode != 0
        else:
            assert result.returncode == 0, result.stderr
        return log.read_text(encoding='utf-8').splitlines()

    return frontend, run


def test_build_spa_skips_npm_ci_while_the_lock_file_and_node_are_unchanged(tmp_path):
    frontend, run = _spa_layout(tmp_path)

    assert run() == ['ci', 'run build']
    assert run() == ['run build']

    (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3, "x": 1}\n', encoding='utf-8')
    assert run() == ['ci', 'run build']
    assert run() == ['run build']

    shutil.rmtree(frontend / 'node_modules')
    assert run() == ['ci', 'run build']

    assert run(node_version='v22.12.0') == ['ci', 'run build']
    assert run(node_version='v22.12.0') == ['run build']


def test_build_spa_runs_npm_ci_when_package_json_changes(tmp_path):
    frontend, run = _spa_layout(tmp_path)

    assert run() == ['ci', 'run build']
    (frontend / 'package.json').write_text('{"name": "spa", "x": 1}\n', encoding='utf-8')
    assert run() == ['ci', 'run build']
    assert run() == ['run build']


def test_a_failed_npm_ci_leaves_no_stamp_and_stops_the_build(tmp_path):
    frontend, run = _spa_layout(tmp_path)
    stamp = frontend / 'node_modules' / '.wiki-polis-lock.sha256'

    assert run() == ['ci', 'run build']
    assert stamp.is_file()

    # The lock file changes and npm ci fails before touching node_modules:
    # the old stamp must not survive, or a rollback of the lock file would
    # skip npm ci on a half-installed tree.
    (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3, "x": 1}\n', encoding='utf-8')
    assert run(ci_fails=True) == ['ci']
    assert not stamp.exists()
    (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3}\n', encoding='utf-8')
    assert run() == ['ci', 'run build']


def _stamp_helpers(tmp_path, body, path):
    """Run a snippet with deps-stamp.sh sourced and the given PATH."""
    script = f'source {shlex.quote(str(DEPS_STAMP_SCRIPT))}\n{body}\n'
    return subprocess.run(
        [shutil.which('bash') or '/bin/bash', '-c', script],
        env={'PATH': path, 'HOME': str(tmp_path)},
        cwd=tmp_path, capture_output=True, text=True,
    )


def test_a_stamp_never_matches_without_a_hash(tmp_path):
    (tmp_path / 'lock').write_text('x\n', encoding='utf-8')
    (tmp_path / 'stamp').write_text('\n', encoding='utf-8')
    empty_bin = tmp_path / 'empty'
    empty_bin.mkdir()
    silent_bin = tmp_path / 'silent'
    silent_bin.mkdir()
    for name in ('sha256sum', 'cat'):
        fake = silent_bin / name
        fake.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        fake.chmod(0o755)
    snippet = (
        'h=$(wiki_polis_deps_hash v1 lock); printf "hash=[%s]\\n" "$h"\n'
        'if wiki_polis_stamp_matches stamp "$h"; then echo MATCH; else echo NOMATCH; fi'
    )

    # No sha256sum (or cat) on PATH: no hash, no match.
    no_command = _stamp_helpers(tmp_path, snippet, str(empty_bin))
    # A sha256sum that prints nothing: no hash, no match.
    empty_output = _stamp_helpers(tmp_path, snippet, str(silent_bin))

    for result in (no_command, empty_output):
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ['hash=[]', 'NOMATCH']


def test_stamp_helpers_match_only_the_written_hash(tmp_path):
    (tmp_path / 'lock').write_text('x\n', encoding='utf-8')
    snippet = (
        'h=$(wiki_polis_deps_hash v1 lock)\n'
        'wiki_polis_stamp_matches stamp "$h" && echo before-write\n'
        'wiki_polis_write_stamp stamp "$h"\n'
        'wiki_polis_stamp_matches stamp "$h" && echo after-write\n'
        'wiki_polis_stamp_matches stamp "$(wiki_polis_deps_hash v2 lock)" || echo other-tag\n'
        'wiki_polis_stamp_matches stamp "$(wiki_polis_deps_hash v1 missing-file)" || echo missing-file\n'
        'wiki_polis_stamp_matches stamp "$(wiki_polis_deps_hash "" lock)" || echo empty-tag\n'
        'ls'
    )
    result = _stamp_helpers(tmp_path, snippet, os.environ.get('PATH', ''))

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[:4] == ['after-write', 'other-tag', 'missing-file', 'empty-tag']
    assert not any('.tmp.' in name for name in lines[4:])


def test_the_hash_fails_on_an_unreadable_file_without_the_callers_pipefail(tmp_path):
    (tmp_path / 'lock').write_text('x\n', encoding='utf-8')
    # bash -c without pipefail: the helper must not rely on the caller's options.
    snippet = (
        'set +o pipefail\n'
        'printf "[%s]\\n" "$(wiki_polis_deps_hash v1 lock missing-file)"\n'
        'printf "[%s]\\n" "$(wiki_polis_deps_hash v1 missing-file lock)"'
    )
    result = _stamp_helpers(tmp_path, snippet, os.environ.get('PATH', ''))

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ['[]', '[]']


def test_the_hash_separates_the_tag_and_each_file(tmp_path):
    (tmp_path / 'ab').write_text('a\nb\n', encoding='utf-8')
    (tmp_path / 'a').write_text('a\n', encoding='utf-8')
    (tmp_path / 'b').write_text('b\n', encoding='utf-8')
    snippet = (
        'wiki_polis_deps_hash v1 ab\n'
        'wiki_polis_deps_hash v1 a b\n'
        "wiki_polis_deps_hash $'v1\\na' b"
    )
    result = _stamp_helpers(tmp_path, snippet, os.environ.get('PATH', ''))

    assert result.returncode == 0, result.stderr
    hashes = result.stdout.splitlines()
    assert len(hashes) == 3 and all(len(h) == 64 for h in hashes)
    assert len(set(hashes)) == 3


def test_deploy_script_keeps_both_pip_installs_behind_the_stamp():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    pip_requirements = '~/www/python/venv/bin/pip install -r ~/wiki-polis/v2/requirements-deploy.txt'
    pip_editable = '~/www/python/venv/bin/pip install --no-deps -e ~/wiki-polis/v2'
    pip_hash = '"$(wiki_polis_pip_hash "$PIP_VENV" "${PIP_INPUTS[@]}")"'
    guard = f'if wiki_polis_stamp_matches "$PIP_STAMP" {pip_hash}; then'
    otherwise = '  echo "    requirements unchanged; skipping pip install"\nelse\n'
    write = f'wiki_polis_write_stamp "$PIP_STAMP" {pip_hash}'

    assert source.count(pip_requirements) == 1
    assert source.count(pip_editable) == 1
    assert 'PIP_VENV=~/www/python/venv\n' in source
    assert 'PIP_STAMP="$PIP_VENV/.wiki-polis-deps.sha256"' in source
    assert 'PIP_INPUTS=(~/wiki-polis/v2/requirements-deploy.txt ~/wiki-polis/v2/pyproject.toml)' in source
    else_at = source.index(guard) + len(guard) + 1
    assert source.index(otherwise) == else_at
    assert else_at < source.index(pip_requirements) < source.index(pip_editable) < source.index(write)
    assert source.index('\nfi\n', source.index(write)) < source.index('==> Building React frontend')


def test_one_off_jobs_replace_build_shell_and_per_secret_lookups():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    assert 'node20' not in source
    assert 'toolforge envvars' not in source
    assert 'run_deploy_job migrate python3.13' in source
    assert 'bash "$HOME/wiki-polis/v2/bin/build-spa.sh"' in (
        REPO_ROOT / 'v2/bin/deploy-job.sh').read_text(encoding='utf-8')


# --- A whole deploy.sh run against fakes (no network, no Toolforge, no real pip) ---

ACCOUNT_GUARD_SCRIPT = REPO_ROOT / 'v2' / 'ops' / 'toolforge-account-guard.sh'
_SITE = 'www/python/venv/lib/python3.13/site-packages'


def _fake_tool(bin_dir, name, body):
    path = bin_dir / name
    path.write_text('#!/bin/sh\n' + body, encoding='utf-8')
    path.chmod(0o755)


class _FakeDeploy:
    """A tool home with a copy of deploy.sh and fakes for git, pip, npm and toolforge.

    The fake pip records its calls and creates the dist-info entry a real
    install would, so the venv's installed state changes as it would.
    """

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.home = tmp_path / 'home'
        repo = self.home / 'wiki-polis'
        for rel, source in (
            ('deploy.sh', DEPLOY_SCRIPT),
            ('v2/ops/deps-stamp.sh', DEPS_STAMP_SCRIPT),
            ('v2/ops/toolforge-account-guard.sh', ACCOUNT_GUARD_SCRIPT),
            ('v2/bin/build-spa.sh', BUILD_SPA_SCRIPT),
        ):
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.read_text(encoding='utf-8'), encoding='utf-8')
        self.deploy = repo / 'deploy.sh'
        self.requirements = repo / 'v2' / 'requirements-deploy.txt'
        self.requirements.write_text('flask==3.1.0\n', encoding='utf-8')
        (repo / 'v2' / 'pyproject.toml').write_text('[project]\nname = "wiki-polis"\n', encoding='utf-8')
        (repo / 'v2' / 'static').mkdir()
        frontend = repo / 'v2' / 'frontend'
        frontend.mkdir(parents=True)
        (frontend / 'package.json').write_text('{"name": "spa"}\n', encoding='utf-8')
        (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3}\n', encoding='utf-8')

        self.site = self.home / _SITE
        (self.site / 'pip-24.0.dist-info').mkdir(parents=True)
        venv_bin = self.home / 'www/python/venv/bin'
        venv_bin.mkdir(parents=True)
        self.stamp = self.home / 'www/python/venv/.wiki-polis-deps.sha256'
        self.log = tmp_path / 'commands.log'

        _fake_tool(venv_bin, 'python', 'echo "Python 3.13.0 (fake)"\n')
        _fake_tool(venv_bin, 'pip', (
            'echo "pip $*" >> "$DEPLOY_TEST_LOG"\n'
            '[ -z "$FAKE_PIP_FAIL" ] || exit 1\n'
            f'site="$HOME/{_SITE}"\n'
            'case "$*" in\n'
            '  "install -r "*) mkdir -p "$site/flask-3.1.0.dist-info" ;;\n'
            '  "install --no-deps -e "*) mkdir -p "$site/wiki_polis-0.1.dist-info" ;;\n'
            'esac\n'
        ))

        bin_dir = tmp_path / 'fakebin'
        bin_dir.mkdir()
        self.bin_dir = bin_dir
        _fake_tool(bin_dir, 'whoami', 'echo tools.wiki-polis-dev\n')
        _fake_tool(bin_dir, 'git', (
            'echo "git $*" >> "$DEPLOY_TEST_LOG"\n'
            'case "$1" in\n'
            '  rev-parse) case "$2" in --abbrev-ref) echo main ;; *) echo 0123456789abcdef0123456789abcdef01234567 ;; esac ;;\n'
            '  ls-files) exit 1 ;;\n'
            '  log) echo fake ;;\n'
            # deploy.sh compares its own hash before and after the checkout.
            '  hash-object) n=$(cat "$FAKE_GIT_HASHES" 2>/dev/null || echo 0); '
            'echo $((n + 1)) > "$FAKE_GIT_HASHES"; '
            'if [ -n "$FAKE_SELF_CHANGES" ] && [ "$n" = 0 ]; then echo before; else echo after; fi ;;\n'
            'esac\n'
            'exit 0\n'
        ))
        _fake_tool(bin_dir, 'toolforge', 'echo "toolforge $*" >> "$DEPLOY_TEST_LOG"\n')
        _fake_tool(bin_dir, 'node', 'echo v20.19.5\n')
        _fake_tool(bin_dir, 'npm', (
            'echo "npm $*" >> "$DEPLOY_TEST_LOG"\n'
            'if [ "$1" = ci ]; then rm -rf node_modules && mkdir node_modules; fi\n'
            # Like vite: the build number is in the file names, and the output folder is emptied.
            'if [ "$1 $2" = "run build" ]; then\n'
            '  n=$(cat "$HOME/.fake-build" 2>/dev/null || echo 1); out="${SPA_OUT_DIR:-../static/spa}"\n'
            '  rm -rf "$out"; mkdir -p "$out/assets"\n'
            '  echo "build $n" > "$out/index.html"; echo "$n" > "$out/assets/index-$n.js"\n'
            '  echo same > "$out/assets/font-same.woff2"\n'
            '  [ ! -e "$HOME/.fake-build-fails" ] || exit 1\n'
            'fi\n'
        ))

        _install_job_fakes(self)

    def run(self, *, pip_fails=False, self_changes=False, migrate=False, verify=False,
            target='main', expect=None):
        self.log.write_text('', encoding='utf-8')
        hashes = self.tmp_path / 'git-hashes'
        hashes.unlink(missing_ok=True)
        env = os.environ.copy()
        env.pop('DEPLOY_REEXEC', None)
        env.update({
            'HOME': str(self.home),
            'PATH': f"{self.bin_dir}:{env.get('PATH', '')}",
            'DEPLOY_TEST_LOG': str(self.log),
            'FAKE_GIT_HASHES': str(hashes),
            'FAKE_PIP_FAIL': '1' if pip_fails else '',
            'FAKE_SELF_CHANGES': '1' if self_changes else '',
        })
        result = subprocess.run(
            ['bash', str(self.deploy), target] + (['--migrate'] if migrate else [])
            + (['--verify-staging'] if verify else [])
            + (['--expect', expect] if expect else []),
            cwd=self.tmp_path, env=env, capture_output=True, text=True,
        )
        return result, self.log.read_text(encoding='utf-8').splitlines()

    @staticmethod
    def pip_calls(lines):
        # 'pip install -r <path>' -> '-r'; 'pip install --no-deps -e <path>' -> '--no-deps -e'
        return [line.split(' ', 2)[2].rsplit(' ', 1)[0]
                for line in lines if line.startswith('pip ')]


def test_deploy_installs_once_then_skips_pip_while_nothing_changed(tmp_path):
    deploy = _FakeDeploy(tmp_path)

    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr
    assert deploy.pip_calls(lines) == ['-r', '--no-deps -e']
    assert 'toolforge webservice --backend=kubernetes python3.13 restart' in lines
    assert deploy.stamp.is_file()

    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr
    assert deploy.pip_calls(lines) == []
    assert 'requirements unchanged; skipping pip install' in result.stdout

    deploy.requirements.write_text('flask==3.1.1\n', encoding='utf-8')
    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr
    assert deploy.pip_calls(lines) == ['-r', '--no-deps -e']


def test_a_failed_pip_install_leaves_no_stamp_and_stops_the_deploy(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    assert deploy.run()[0].returncode == 0
    assert deploy.stamp.is_file()
    deploy.requirements.write_text('flask==3.1.1\n', encoding='utf-8')

    result, lines = deploy.run(pip_fails=True)

    assert result.returncode != 0
    assert deploy.pip_calls(lines) == ['-r']
    assert not deploy.stamp.exists()
    assert not any(line.startswith('toolforge webservice') for line in lines)


def test_a_venv_changed_outside_deploy_sh_gets_a_full_install(tmp_path):
    # Deploying a pre-#536 revision re-execs that revision's deploy.sh, which
    # installs its own requirements without touching the stamp; so does the
    # guide's manual pip step. The lock files are back to what the stamp
    # recorded, but the venv is not: the next deploy must install again.
    deploy = _FakeDeploy(tmp_path)
    assert deploy.run()[0].returncode == 0

    shutil.rmtree(deploy.site / 'flask-3.1.0.dist-info')
    (deploy.site / 'flask-2.3.0.dist-info').mkdir()

    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr
    assert deploy.pip_calls(lines) == ['-r', '--no-deps -e']


def test_a_second_deploy_is_refused_while_one_is_running(tmp_path):
    import fcntl

    deploy = _FakeDeploy(tmp_path)
    with open(deploy.home / '.wiki-polis-deploy.lock', 'a') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result, lines = deploy.run()

    assert result.returncode == 1
    assert 'another deploy.sh is running' in result.stderr
    assert lines == []

    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr


def test_the_self_restart_keeps_the_deploy_lock(tmp_path):
    deploy = _FakeDeploy(tmp_path)

    result, lines = deploy.run(self_changes=True)

    assert result.returncode == 0, result.stderr
    assert 'restarting with the new version' in result.stdout
    assert lines.count('git fetch --prune origin') == 2
    assert deploy.pip_calls(lines) == ['-r', '--no-deps -e']


def _use_webservice_job(deploy, *, fail_step=''):
    (deploy.home / '.wiki-polis-jobs-webservice').touch()
    _install_job_fakes(deploy, fail_step=fail_step)


def _install_job_fakes(deploy, *, fail_step=''):
    shutil.copyfile(REPO_ROOT / 'v2/bin/deploy-job.sh',
                    deploy.home / 'wiki-polis/v2/bin/deploy-job.sh')
    _fake_tool(deploy.home / 'www/python/venv/bin', 'flask', (
        'test "$PWD" = "$HOME/wiki-polis/v2" && test "$MIGRATION_MODE" = 1 || exit 1\n'
        'echo "flask $*" >> "$DEPLOY_TEST_LOG"\n'
    ))
    # FAKE_CHECK_EXIT is what v2/ops/check_migrations.py would answer.
    _fake_tool(deploy.home / 'www/python/venv/bin', 'python', (
        'if [ "$1" != -m ]; then echo "Python 3.13.0 (fake)"; exit 0; fi\n'
        'test "$PWD" = "$HOME/wiki-polis/v2" && test "$MIGRATION_MODE" = 1 || exit 1\n'
        'echo "python $*" >> "$DEPLOY_TEST_LOG"\n'
        'exit "$(cat "$HOME/.fake-check" 2>/dev/null || echo 0)"\n'
    ))
    _fake_tool(deploy.bin_dir, 'toolforge', (
        'echo "toolforge $*" >> "$DEPLOY_TEST_LOG"\n'
        'if [ "$1 $2" = "jobs list" ]; then cat "$HOME/.fake-jobs" 2>/dev/null; exit 0; fi\n'
        'if [ "$1 $2" = "jobs run" ]; then\n'
        '  while [ "$1" != "--command" ]; do shift; done\n'
        '  cd "$HOME" || exit 1\n'
        '  set -- $2; step=$3\n'
        f'  if [ "$step" != "{fail_step}" ]; then "$@"; fi\n'
        '  exit 0\n'
        'fi\n'
        'case "$*" in *restart*) [ ! -e "$HOME/.fake-restart-fails" ] || exit 1 ;; esac\n'
    ))


def test_jobs_deploy_uses_injected_envvars_and_restarts_only_the_job(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    _use_webservice_job(deploy)
    result, lines = deploy.run(migrate=True)
    assert result.returncode == 0, result.stderr
    jobs = [line for line in lines if line.startswith('toolforge jobs run')]
    assert len(jobs) == 2
    assert 'proto-deploy-build --image node22' in jobs[0] and '--mem 2Gi' in jobs[0]
    assert 'proto-deploy-migrate --image python3.13' in jobs[1]
    assert all('--mount all' in line and '--retry 0' in line and '--wait 1200' in line for line in jobs)
    assert not any(line.startswith(('toolforge envvars', 'toolforge webservice')) for line in lines)
    assert lines[-2:] == ['toolforge jobs restart webservice', 'toolforge jobs show webservice']
    assert 'Restart command took' in result.stdout
    assert lines.count('flask --app app db upgrade') == 1
    assert lines.count('npm run build') == 1
    assert not any(path.is_dir() for path in deploy.home.glob('.wiki-polis-deploy.*'))


@pytest.mark.parametrize('step', ['build', 'migrate'])
def test_jobs_deploy_requires_a_success_receipt_before_restart(tmp_path, step):
    deploy = _FakeDeploy(tmp_path)
    _use_webservice_job(deploy, fail_step=step)
    result, lines = deploy.run(migrate=True)
    assert result.returncode != 0
    assert f'Deploy step {step} failed' in result.stderr
    # These jobs log to files, which `toolforge jobs logs` refuses to read.
    assert f'tail -50 ~/proto-deploy-{step}.err ~/proto-deploy-{step}.out' in result.stderr
    assert 'jobs logs' not in result.stderr
    assert not any('restart' in line for line in lines)


def test_jobs_deploy_without_migrate_does_not_run_flask(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    _use_webservice_job(deploy)
    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr
    assert not any('proto-deploy-migrate' in line or line.startswith('flask ') for line in lines)


def test_missing_webservice_job_aborts_before_checkout(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    _use_webservice_job(deploy)
    _fake_tool(deploy.bin_dir, 'toolforge', 'echo "$*" >> "$DEPLOY_TEST_LOG"\nexit 1\n')
    result, lines = deploy.run()
    assert result.returncode != 0
    assert lines == ['jobs show webservice']


@pytest.mark.parametrize('failed_program', ['npm', 'flask'])
def test_failing_job_command_cannot_write_a_success_receipt(tmp_path, failed_program):
    deploy = _FakeDeploy(tmp_path)
    _use_webservice_job(deploy)
    bindir = deploy.bin_dir if failed_program == 'npm' else deploy.home / 'www/python/venv/bin'
    _fake_tool(bindir, failed_program, 'exit 1\n')
    result, lines = deploy.run(migrate=True)
    assert result.returncode != 0
    assert not any('restart' in line for line in lines)
    assert not list(deploy.home.glob('.wiki-polis-deploy.*/success'))


def test_legacy_service_uses_jobs_for_build_and_migration_then_its_own_restart(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    result, lines = deploy.run(migrate=True)
    assert result.returncode == 0, result.stderr
    assert lines.count('flask --app app db upgrade') == 1
    assert lines.count('npm run build') == 1
    assert lines[-1] == 'toolforge webservice --backend=kubernetes python3.13 restart'
    assert not any('envvars' in line for line in lines)


def test_verification_is_explicit_and_never_targets_production(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    _fake_tool(deploy.bin_dir, 'python3', 'echo "verify $*" >> "$DEPLOY_TEST_LOG"\n')
    result, lines = deploy.run(verify=True)
    assert result.returncode == 0, result.stderr
    assert 'readiness 0123456789abcdef0123456789abcdef01234567 --elapsed' in lines[-1]
    _fake_tool(deploy.bin_dir, 'whoami', 'echo tools.wiki-polis\n')
    result, lines = deploy.run(verify=True)
    assert result.returncode != 0 and not lines


def test_deploy_is_refused_while_a_job_of_an_earlier_deploy_exists(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    jobs = deploy.home / '.fake-jobs'
    jobs.write_text('phase-scheduler\nproto-deploy-migrate\n', encoding='utf-8')

    result, lines = deploy.run()

    assert result.returncode == 1
    assert 'proto-deploy-migrate' in result.stderr
    assert lines == ['toolforge jobs list --output name']

    jobs.write_text('phase-scheduler\nwebservice\n', encoding='utf-8')
    result, lines = deploy.run()
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(('check_exit', 'message'), [
    (3, 'run the same command again with --migrate'),   # migrations pending
    (1, 'Deploy step check failed'),                    # the check itself failed
])
def test_deploy_without_migrate_stops_before_the_build_unless_the_database_is_current(
        tmp_path, check_exit, message):
    deploy = _FakeDeploy(tmp_path)
    (deploy.home / '.fake-check').write_text(str(check_exit), encoding='utf-8')

    result, lines = deploy.run()
    assert result.returncode != 0
    assert message in result.stderr
    assert not any(line.startswith('npm ') or 'restart' in line for line in lines)

    # With --migrate the migration itself is the answer.
    result, lines = deploy.run(migrate=True)
    assert result.returncode == 0, result.stderr
    assert not any('ops.check_migrations' in line for line in lines)


@pytest.mark.parametrize(('database_at', 'expected'), [
    ('head', 0),
    ('b759c0de0001', 3),      # behind: production before this release
    (None, 3),                # never stamped
    ('fffffffffff1', 0),      # unknown to this code: ahead of it, after a rollback
])
def test_the_migration_check_compares_the_database_with_the_code(tmp_path, database_at, expected):
    import sqlite3

    from alembic.script import ScriptDirectory

    v2 = REPO_ROOT / 'v2'
    if database_at == 'head':
        database_at = ScriptDirectory(str(v2 / 'migrations')).get_current_head()
    path = tmp_path / 'check.db'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)')
        if database_at:
            connection.execute('INSERT INTO alembic_version VALUES (?)', (database_at,))
    env = {'PATH': os.environ.get('PATH', os.defpath), 'PYTHON_DOTENV_DISABLED': '1',
           'MIGRATION_MODE': '1', 'SECRET_KEY': '0' * 40, 'DATABASE_URL': f'sqlite:///{path}'}
    result = subprocess.run([sys.executable, '-m', 'ops.check_migrations'],
                            cwd=v2, env=env, capture_output=True, text=True)
    assert result.returncode == expected, result.stderr


def _live_frontend(deploy):
    spa = deploy.home / 'wiki-polis/v2/static/spa'
    return ((spa / 'index.html').read_text(encoding='utf-8').strip(),
            sorted(path.name for path in (spa / 'assets').iterdir()))


def _deploy_build(deploy, number, **options):
    (deploy.home / '.fake-build').write_text(str(number), encoding='utf-8')
    return deploy.run(**options)


def test_each_deploy_serves_the_new_frontend_and_keeps_the_previous_builds_files(tmp_path):
    deploy = _FakeDeploy(tmp_path)
    # What an older deploy.sh left: a build straight in static/spa, without a file list.
    assets = deploy.home / 'wiki-polis/v2/static/spa/assets'
    assets.mkdir(parents=True)
    (assets.parent / 'index.html').write_text('build 0\n', encoding='utf-8')
    (assets / 'index-0.js').write_text('0\n', encoding='utf-8')

    for number in (1, 2, 3):
        result, _lines = _deploy_build(deploy, number)
        assert result.returncode == 0, result.stderr
        # Open pages keep working for one deploy; older builds do not pile up.
        assert _live_frontend(deploy) == (
            f'build {number}', ['font-same.woff2', f'index-{number - 1}.js', f'index-{number}.js'])


@pytest.mark.parametrize('failure', ['build', 'migrate', 'restart'])
@pytest.mark.parametrize('jobs_service', [False, True])
def test_a_failed_deploy_leaves_the_old_frontend_in_place(tmp_path, failure, jobs_service):
    deploy = _FakeDeploy(tmp_path)
    if jobs_service:
        _use_webservice_job(deploy)
    assert _deploy_build(deploy, 1)[0].returncode == 0
    before = _live_frontend(deploy)

    if failure == 'build':      # as when the report PDF bundle fails after the site's bundle
        flag = deploy.home / '.fake-build-fails'
    elif failure == 'restart':
        flag = deploy.home / '.fake-restart-fails'
    else:
        flag = deploy.home / '.fake-unused'
        if failure == 'migrate':
            _install_job_fakes(deploy, fail_step='migrate')
    flag.touch()
    result, lines = _deploy_build(deploy, 2, migrate=True)
    assert result.returncode != 0
    assert _live_frontend(deploy) == before
    assert any('restart' in line for line in lines) == (failure == 'restart')

    # The next deploy recovers without help.
    flag.unlink()
    _install_job_fakes(deploy)
    result, _lines = _deploy_build(deploy, 2, migrate=True)
    assert result.returncode == 0, result.stderr
    assert _live_frontend(deploy)[0] == 'build 2'


# --- Deploying a commit, with real git ---

def _git(cwd, *args):
    return subprocess.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.org', *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def git_deploy(tmp_path):
    """A _FakeDeploy whose checkout is a real clone; yields it and commits by name."""
    if shutil.which('git') is None:
        pytest.skip('needs git')
    deploy = _FakeDeploy(tmp_path)
    (deploy.bin_dir / 'git').unlink()
    repo = deploy.home / 'wiki-polis'
    (repo / '.gitignore').write_text(
        'node_modules\nv2/frontend/dist/\nv2/static/spa/\n', encoding='utf-8')
    new_script = deploy.deploy.read_text(encoding='utf-8')
    commits = {}

    def commit(name, script):
        deploy.deploy.write_text(script, encoding='utf-8')
        (repo / 'version').write_text(name, encoding='utf-8')
        _git(repo, 'add', '-A')
        _git(repo, 'commit', '-m', name)
        commits[name] = _git(repo, 'rev-parse', 'HEAD')

    _git(repo, 'init', '-b', 'main')
    commit('ancient', '#!/usr/bin/env bash\necho ancient\n')
    commit('earlier', new_script + '# earlier\n')
    commit('tip', new_script)
    origin = tmp_path / 'origin.git'
    _git(tmp_path, 'clone', '--bare', str(repo), str(origin))
    _git(repo, 'remote', 'add', 'origin', str(origin))
    commit('unpushed', new_script + '# unpushed\n')
    _git(repo, 'checkout', '-B', 'main', commits['tip'])
    return deploy, commits


@pytest.mark.parametrize('length', [7, 40])
def test_deploy_rolls_back_to_a_commit_on_an_origin_branch(git_deploy, length):
    deploy, commits = git_deploy
    repo = deploy.home / 'wiki-polis'

    # deploy.sh differs there, so this includes the restart from that revision's script.
    result, lines = deploy.run(target=commits['earlier'][:length])

    assert result.returncode == 0, result.stderr
    assert 'restarting with the new version' in result.stdout
    assert _git(repo, 'rev-parse', 'HEAD') == commits['earlier']
    assert lines[-1].startswith('toolforge webservice')

    result, _lines = deploy.run(target='main')
    assert result.returncode == 0, result.stderr
    assert _git(repo, 'rev-parse', '--abbrev-ref', 'HEAD') == 'main'
    assert _git(repo, 'rev-parse', 'HEAD') == commits['tip']


@pytest.mark.parametrize(('target', 'expect'), [
    ('unpushed', None),            # not on any origin branch
    ('ancient', None),             # its own deploy.sh would not understand the commit
    ('0' * 40, None),              # does not exist
    ('earlier', '0' * 40),         # --expect still holds
])
def test_deploy_refuses_a_commit_it_cannot_vouch_for(git_deploy, target, expect):
    deploy, commits = git_deploy
    repo = deploy.home / 'wiki-polis'

    result, lines = deploy.run(target=commits.get(target, target), expect=expect)

    assert result.returncode == 1
    assert _git(repo, 'rev-parse', 'HEAD') == commits['tip']
    assert lines == ['toolforge jobs list --output name']
