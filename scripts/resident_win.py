"""Fixed-snapshot Windows worker. No private output, cross-job uploads, or key files."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from .private_checkout import HOST_KEY
from .resident_ci import KEY_ENV, SOURCE_URL
from .resident_compile import APPROVED, compile_source, validate_policy

QUIET = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
AGENT = 'exec /usr/bin/ssh-agent -a "$(/usr/bin/cygpath -u "$CI_SLOT")/a" -t 300 /usr/bin/bash --noprofile --norc -c "$1"'
EMPTY = '/usr/bin/ssh-add -l >/dev/null 2>&1; test "$?" -eq 1'
FETCH = """
set -eu
trap 'exit 71' ERR
/usr/bin/ssh-add -t 300 - >/dev/null 2>&1
trap 'exit 72' ERR
export PATH=/usr/bin:/cmd:$PATH
export CI_TRACK=$(/usr/bin/cygpath -u "$CI_SLOT")
export HOME="$CI_TRACK"
export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_LFS_SKIP_SMUDGE=1
export GIT_SSH_COMMAND='/usr/bin/ssh -F /dev/null -o BatchMode=yes -o IdentityFile=none -o StrictHostKeyChecking=yes -o HostKeyAlgorithms=ssh-ed25519 -o GlobalKnownHostsFile=/dev/null -o UserKnownHostsFile="$CI_TRACK/trust"'
cd "$(/usr/bin/cygpath -u "$CI_DEST")"
git init -q
git config --local core.hooksPath /dev/null
git config --local core.longpaths true
git remote add origin "$CI_ORIGIN"
trap 'exit 73' ERR
git fetch -q --no-tags --depth=2 origin "$CI_APPROVED"
trap 'exit 74' ERR
git -c advice.detachedHead=false checkout -q --detach "$CI_APPROVED"
trap 'exit 75' ERR
test "$(git rev-parse --verify HEAD)" = "$CI_APPROVED"
"""


class TransportPhaseFailure(Exception):
    """Only these fixed labels can reach public status; private diagnostics remain discarded."""
    LABELS = {71: 'agent admission', 72: 'workspace preparation', 73: 'source transfer',
              74: 'materialization', 75: 'version verification'}

    def __init__(self, code):
        self.phase = self.LABELS.get(code, 'transport bootstrap')


def native():
    if os.name != 'nt' or os.environ.get('RUNNER_ARCH') != 'ARM64':
        raise ValueError('Wrong runner')
    subprocess.run(['node', '-e', "if(process.platform!=='win32'||process.arch!=='arm64'||!process.version.startsWith('v22.'))process.exit(1)"], **QUIET)


def transport(root, source, use_key):
    bash = Path(shutil.which('git')).resolve().parent.parent / 'bin/bash.exe'
    with tempfile.TemporaryDirectory(dir=root, prefix='wa-') as slot:
        env = {k: os.environ[k] for k in ('PATH','SystemRoot','WINDIR','COMSPEC','TMP','TEMP','USERPROFILE','PATHEXT') if k in os.environ}
        env.update(CI_SLOT=slot, CI_DEST=str(source), CI_APPROVED=APPROVED, CI_ORIGIN=SOURCE_URL)
        if use_key:
            source.mkdir(mode=0o700)
            (Path(slot) / 'trust').write_bytes(HOST_KEY.encode('ascii'))
            data = (os.environ.pop(KEY_ENV).replace('\r\n','\n').rstrip('\n')+'\n').encode()
        else:
            data = b''
        try:
            subprocess.run([str(bash),'--noprofile','--norc','-c',AGENT,'worker',FETCH if use_key else EMPTY],
                           env=env, input=data, timeout=305, **QUIET)
        except subprocess.CalledProcessError as exc:
            raise TransportPhaseFailure(exc.returncode) from None


def clean(paths):
    def retry(func, path, _):
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        func(path)
    for path in paths:
        if path.exists():
            shutil.rmtree(path, onerror=retry)


def main(op):
    root=Path(os.environ['RUNNER_TEMP'])
    source, output=root/'resident-compile-source',root/'resident-compile-output'
    if op=='clean':
        clean((source,output))
        return
    validate_policy()
    if op=='policy':
        return
    native()
    if op=='ready':
        transport(root,source,False)
    elif op=='checkout':
        transport(root,source,True)
    elif op=='compile':
        compile_source(source,output)
    elif op=='verify':
        subprocess.run(['node',str(Path(__file__).with_name('resident_win_self.mjs').resolve())],
                       cwd=source,stdin=subprocess.DEVNULL,timeout=75,**QUIET)
    else:
        raise ValueError('Unknown operation')


if __name__=='__main__':
    try:
        main(sys.argv[1])
        print('Approved stage: passed.')
    except TransportPhaseFailure as exc:
        print('Approved '+exc.phase+': failed; diagnostics withheld.',file=sys.stderr)
        sys.exit(1)
    except Exception:
        print('Approved stage: failed; diagnostics withheld.',file=sys.stderr)
        sys.exit(1)
