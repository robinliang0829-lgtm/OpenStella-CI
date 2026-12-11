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
test -x /usr/bin/ssh.exe
test -f "$CI_TRACK/trust"
# Use native paths for Git for Windows. Only public trust configuration
# goes into these temporary files; the identity stays inside the agent.
ssh_exe=$(cygpath -am /usr/bin/ssh.exe)
ssh_cfg=$(cygpath -am "$CI_TRACK/config")
trust_file=$(cygpath -am "$CI_TRACK/trust")
empty_file=$(cygpath -am "$CI_TRACK/empty-known-hosts")
: > "$CI_TRACK/empty-known-hosts"
printf '%s\\n' 'Host *' '  BatchMode yes' '  IdentityFile none' '  StrictHostKeyChecking yes' '  HostKeyAlgorithms ssh-ed25519' "  GlobalKnownHostsFile \\"$empty_file\\"" "  UserKnownHostsFile \\"$trust_file\\"" > "$CI_TRACK/config"
printf -v GIT_SSH_COMMAND "'%s' -F '%s'" "$ssh_exe" "$ssh_cfg"
export GIT_SSH_COMMAND GIT_SSH_VARIANT=ssh
export MSYS2_ENV_CONV_EXCL=GIT_SSH_COMMAND
cd "$(/usr/bin/cygpath -u "$CI_DEST")"
git init -q
git config --local core.hooksPath /dev/null
git config --local core.longpaths true
git remote add origin "$CI_ORIGIN"
trap 'exit 73' ERR
# Classify a failed transfer in memory only. Never print the git/SSH message.
export LC_ALL=C
if transfer_status=$(git fetch -q --no-tags --depth=2 origin "$CI_APPROVED" 2>&1); then
    unset transfer_status
else
    case "$transfer_status" in
        *"Host key verification failed"*|*"host key is known"*|*"REMOTE HOST IDENTIFICATION HAS CHANGED"*) exit 81 ;;
        *"Permission denied (publickey"*|*"agent refused operation"*|*"sign_and_send_pubkey"*) exit 82 ;;
        *"Could not resolve hostname"*|*"Connection timed out"*|*"Connection refused"*|*"Connection reset"*|*"Connection closed"*|*"ssh_exchange_identification"*|*"kex_exchange_identification"*) exit 83 ;;
        *"not our ref"*|*"unadvertised object"*|*"couldn't find remote ref"*) exit 84 ;;
        *"Repository not found"*|*"repository not found"*) exit 85 ;;
        *"cannot run"*|*"cannot spawn"*) exit 86 ;;
        *"No such file or directory"*) exit 87 ;;
        *) exit 73 ;;
    esac
fi
trap 'exit 74' ERR
git -c advice.detachedHead=false checkout -q --detach "$CI_APPROVED"
trap 'exit 75' ERR
test "$(git rev-parse --verify HEAD)" = "$CI_APPROVED"
"""


class TransportPhaseFailure(Exception):
    """Only these fixed labels can reach public status; private diagnostics remain discarded."""
    LABELS = {71: 'agent admission', 72: 'workspace preparation', 73: 'source transfer',
              74: 'materialization', 75: 'version verification',
              81: 'server verification', 82: 'identity negotiation', 83: 'transport connection',
              84: 'object selection', 85: 'source lookup', 86: 'transport execution', 87: 'transport file lookup'}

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
