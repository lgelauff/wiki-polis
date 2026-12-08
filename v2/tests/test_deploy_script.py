"""Static safety checks for the Toolforge deploy entry point."""

import os
import shlex
import shutil
import subprocess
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
    assert '--mem 2Gi node20 shell' in source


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
    (frontend / 'package-lock.json').write_text('{"lockfileVersion": 3}\n', encoding='utf-8')

    bin_dir = tmp_path / 'fakebin'
    bin_dir.mkdir()
    log = tmp_path / 'npm.log'
    npm = bin_dir / 'npm'
    npm.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$*" >> "$NPM_TEST_LOG"\n'
        'if [ "$1" = ci ]; then rm -rf node_modules && mkdir node_modules; fi\n',
        encoding='utf-8',
    )
    npm.chmod(0o755)
    node = bin_dir / 'node'
    node.write_text('#!/bin/sh\nprintf "%s\\n" "$FAKE_NODE_VERSION"\n', encoding='utf-8')
    node.chmod(0o755)

    def run(node_version='v20.19.5'):
        log.write_text('', encoding='utf-8')
        env = os.environ.copy()
        env.update({
            'PATH': f"{bin_dir}:{env.get('PATH', '')}",
            'NPM_TEST_LOG': str(log),
            'FAKE_NODE_VERSION': node_version,
        })
        subprocess.run(['bash', str(script)], check=True, env=env, cwd=tmp_path)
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


def test_deploy_script_keeps_both_pip_installs_behind_the_stamp():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    pip_requirements = '~/www/python/venv/bin/pip install -r ~/wiki-polis/v2/requirements-deploy.txt'
    pip_editable = '~/www/python/venv/bin/pip install --no-deps -e ~/wiki-polis/v2'
    guard = 'if wiki_polis_stamp_matches "$PIP_STAMP" "$PIP_HASH"; then'
    otherwise = '  echo "    requirements unchanged; skipping pip install"\nelse\n'
    write = 'wiki_polis_write_stamp "$PIP_STAMP" "$PIP_HASH"'

    assert source.count(pip_requirements) == 1
    assert source.count(pip_editable) == 1
    assert 'PIP_STAMP=~/www/python/venv/.wiki-polis-deps.sha256' in source
    assert 'v2/requirements-deploy.txt ~/wiki-polis/v2/pyproject.toml)' in source
    assert 'venv/bin/python -VV' in source
    else_at = source.index(guard) + len(guard) + 1
    assert source.index(otherwise) == else_at
    assert else_at < source.index(pip_requirements) < source.index(pip_editable) < source.index(write)
    assert source.index('\nfi\n', source.index(write)) < source.index('==> Building React frontend')


def test_deploy_script_builds_the_spa_with_build_spa_sh_on_both_paths():
    source = DEPLOY_SCRIPT.read_text(encoding='utf-8')
    assert 'bash ~/wiki-polis/v2/bin/build-spa.sh' in source
    assert '"$HOME/wiki-polis/v2/bin/build-spa.sh"' in source
    assert 'npm ci' not in source.replace('`npm ci`', '')
    # node20 stays until a node22 Toolforge image is confirmed (#536 part a).
    assert '--mem 2Gi node20 shell' in source
