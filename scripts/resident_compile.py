"""Owner-dispatched, compile-only profile. The existing full profile is independent."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

from .ci_request import trusted_ci_sha
from .private_checkout import checkout
from .resident_ci import CI_OWNER, CI_REPOSITORY, KEY_ENV, SOURCE_URL

# Reviewed, static singleton; no event field can select a source or command.
APPROVED = 'b126c51ea4b552e717c8c93fec3cf1c00082d28c'


def validate_policy():
    expected = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
                'GITHUB_REPOSITORY': CI_REPOSITORY, 'GITHUB_ACTOR': CI_OWNER,
                'GITHUB_TRIGGERING_ACTOR': CI_OWNER}
    if any(os.environ.get(k) != v for k, v in expected.items()) or os.environ.get('RUNNER_DEBUG') == '1':
        raise ValueError('Untrusted context')
    trusted_ci_sha(os.environ['GITHUB_WORKFLOW_SHA'], os.environ['GITHUB_WORKSPACE'])


def compile_source(source, output):
    head = subprocess.run(['git', 'rev-parse', '--verify', 'HEAD'], cwd=source,
                          capture_output=True, check=True).stdout.strip()
    if head != APPROVED.encode() or (source / '.npmrc').exists():
        raise ValueError('Unexpected source')
    manifest = json.loads((source / 'package.json').read_bytes())
    if manifest.get('scripts', {}).get('build') != 'tsc -p tsconfig.json':
        raise ValueError('Unexpected build')
    lock = json.loads((source / 'package-lock.json').read_bytes())['packages']
    for entry in lock.values():
        if 'resolved' in entry:
            url = urlsplit(entry['resolved'])
            if (url.scheme, url.netloc) != ('https', 'registry.npmjs.org') or not entry.get('integrity'):
                raise ValueError('Unexpected dependency')
    output.mkdir(mode=0o700)
    system = ('PATH', 'HOME', 'LANG', 'TMPDIR')
    if os.name == 'nt':
        system += ('SystemRoot', 'WINDIR', 'PATHEXT', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA')
    env = {k: os.environ[k] for k in system if k in os.environ}
    env.update(npm_config_cache=str(output / 'cache'), npm_config_ignore_scripts='true',
               npm_config_userconfig=os.devnull, npm_config_audit='false',
               npm_config_fund='false', npm_config_update_notifier='false')
    node = shutil.which('node', path=env['PATH'])
    if not node:
        raise ValueError('Node unavailable')
    npm = ([node, str(Path(node).parent / 'node_modules/npm/bin/npm-cli.js')]
           if os.name == 'nt' else ['npm'])
    commands = ([*npm, 'ci', '--ignore-scripts', '--no-audit', '--no-fund'],
                ['node', 'node_modules/typescript/bin/tsc', '-p', 'tsconfig.json'])
    for command in commands:
        subprocess.run(command, cwd=source, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def main(op):
    root = Path(os.environ['RUNNER_TEMP'])
    source, output = root / 'resident-compile-source', root / 'resident-compile-output'
    if op == 'clean':
        for path in (source, output):
            if path.exists():
                shutil.rmtree(path)
        return
    validate_policy()
    if op == 'policy':
        return
    if op == 'checkout':
        checkout(APPROVED, os.environ.pop(KEY_ENV), source, source_url=SOURCE_URL,
                 approved_feature_shas=frozenset({APPROVED}), key_env=KEY_ENV)
    elif op == 'compile':
        compile_source(source, output)
    else:
        raise ValueError('Unknown stage')


if __name__ == '__main__':
    try:
        main(sys.argv[1])
        print('Approved stage: passed.')
    except Exception:
        print('Approved stage: failed; diagnostics withheld.', file=sys.stderr)
        sys.exit(1)
