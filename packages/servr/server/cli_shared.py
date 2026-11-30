"""The code that the two CLIs of this package share: `artifactr` (the files of the store) and `servr` (the server).

The exit with a message, the reads of the configuration, the addresses of the pages, the /healthz answer of the
server and the port check. Each CLI puts the folder of this file first on sys.path and imports it, so the code
exists once. Python 3 standard library only.
"""
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys

import artifactr_store as store_lib

# The package root from the real path of this file: the CLIs find it through their ~/.local/bin and skill links.
PACKAGE = Path(os.path.realpath(__file__)).parents[1]
SERVER = PACKAGE / 'server' / 'servr_server.py'
HEALTH_TIMEOUT = 2
SCAN_TIMEOUT = 300
# A test seam, not a setting: a command line (shlex form) that scans the files of its working directory.
SCAN_ENV = 'ARTIFACTR_SCAN_COMMAND'
# A test seam, not a setting: a command line (shlex form) that replaces the program ssh of the remote store. Walkr
# reads the same name.
SSH_ENV = 'SERVR_SSH_COMMAND'
SSH_OPTIONS = ('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-T', '-a', '-x')
REMOTE_TIMEOUT = 30
REMOTE_MISSING = 127
# The programs that a call on the remote store runs: artifactr for the store, servr for status and travelr put.
REMOTE_PROGRAMS = ('artifactr', 'servr')


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def config():
    try:
        return store_lib.load_config()
    except store_lib.ConfigError as error:
        raise Stop(2, str(error)) from None


def port_of(data):
    try:
        return store_lib.port_of(data)
    except store_lib.ConfigError as error:
        raise Stop(2, str(error)) from None


def retention_of(data):
    try:
        return store_lib.retention_of(data)
    except store_lib.ConfigError as error:
        raise Stop(2, str(error)) from None


def remote_of(data):
    try:
        return store_lib.remote_of(data)
    except store_lib.ConfigError as error:
        raise Stop(2, str(error)) from None


def index_url(port):
    """The root page: the links to /artifactr, /walkr and /memory/."""
    return f'http://127.0.0.1:{port}/'


def artifactr_url(port):
    """The artifactr page: the index of the stored artifacts."""
    return f'http://127.0.0.1:{port}/artifactr'


def walkr_page_url(port):
    """The Walkr information page of the server. It holds no secret and is not the private Walkr address."""
    return f'http://127.0.0.1:{port}/walkr'


def view_url(port, slug):
    """The viewer page of one artifact: a bar with the facts and the links, and the artifact in a frame."""
    return f'http://127.0.0.1:{port}/v/{slug}'


def plain(value, limit=store_lib.TITLE):
    """One line of text: control characters become spaces, so the tab-separated list stays one line each."""
    return re.sub(r'[\x00-\x1f\x7f]+', ' ', str(value)).strip()[:limit]


def healthz(port, timeout=HEALTH_TIMEOUT):
    """The JSON value of a 200 answer to GET /healthz on 127.0.0.1:port, or None."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        connection.request('GET', '/healthz')
        reply = connection.getresponse()
        return json.loads(reply.read(4096).decode('utf-8')) if reply.status == 200 else None
    except (OSError, http.client.HTTPException, ValueError, UnicodeDecodeError):
        return None
    finally:
        connection.close()


def earlier_server(port):
    """Advice when the program on the port answers /healthz as the server of an earlier kit version did, else ''.

    That server (`node server.mjs`) sent {"status": "ok"} with no `service` key. The CLI sends it no signal."""
    data = healthz(port)
    if not (isinstance(data, dict) and data.get('status') == 'ok' and 'service' not in data):
        return ''
    return ('the program on the port is probably the artifact server of an earlier kit version. To stop it, find '
            f"the process that listens on the port with ss -ltnp 'sport = :{port}' (Linux) or "
            f'lsof -nP -iTCP:{port} -sTCP:LISTEN (macOS), then end it with kill <PID>')


def valid_pid(value):
    """A PID that a signal can name alone: 0 and -1 would reach a process group or each process."""
    return type(value) is int and value > 1


def health(port, timeout=HEALTH_TIMEOUT):
    """The /healthz answer of the tenant-servr server of this user on 127.0.0.1:port as a dict, or None.

    A server of another user ID, or one that sends no user ID, is another program on the port."""
    data = healthz(port, timeout)
    if (isinstance(data, dict) and data.get('service') == store_lib.SERVICE and valid_pid(data.get('pid'))
            and type(data.get('uid')) is int and data['uid'] == os.getuid()):
        return data
    return None


def port_free(port):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.settimeout(1)
        if probe.connect_ex(('127.0.0.1', port)) == 0:
            return False
    finally:
        probe.close()
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as the server does; a TIME_WAIT port is free
        probe.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def kit_scanner():
    """`<kit>/scripts/scan.sh --level warn tree` when the CLI runs from a kit tree, else None."""
    kit = PACKAGE.parents[1]
    scan = kit / 'scripts' / 'scan.sh'
    if scan.is_file() and (kit / 'config' / 'manifest.json').is_file():
        return ['sh', str(scan), '--level', 'warn', 'tree']
    return None


def find_scanner(quiet=False):
    line = os.environ.get(SCAN_ENV)
    if line:
        if not quiet:
            print(f'warning: {SCAN_ENV} is set (a test seam); the kit scanner does not run', file=sys.stderr)
        return shlex.split(line)
    return kit_scanner()


def remote_script(program):
    """The remote shell gives the words of a call to this script as "$@": `program` of the remote PATH, else
    ~/.local/bin/<program>, else exit 127. Without HERDR_ENV, a remote open starts no Sheprd."""
    if program not in REMOTE_PROGRAMS:
        raise ValueError(program)
    return ('unset HERDR_ENV; '
            f'if command -v {program} >/dev/null 2>&1; then exec {program} "$@"; fi; '
            f'if [ -x "$HOME/.local/bin/{program}" ]; then exec "$HOME/.local/bin/{program}" "$@"; fi; '
            'exit 127')


def ssh_program(quiet=False):
    line = os.environ.get(SSH_ENV)
    if line:
        if not quiet:
            print(f'warning: {SSH_ENV} is set (a test seam); the program ssh does not run', file=sys.stderr)
        return shlex.split(line)
    return ['ssh']


def remote_command(words, program='artifactr'):
    """The command line for the remote shell. Each word is quoted with shlex.quote and joined here, so the remote
    shell gives each word to sh as it is: a title such as $(id) stays text. A call of artifactr gets --here, so the
    remote side uses its own store."""
    here = ['--here'] if program == 'artifactr' else []
    return ' '.join(shlex.quote(word) for word in ('sh', '-c', remote_script(program), program, *here, *words))


def remote_call(host, words, data=b'', timeout=REMOTE_TIMEOUT, lost='nothing is changed', program='artifactr',
                quiet=False):
    """Run `artifactr --here WORDS` (or `servr WORDS`) on the computer `host` with one ssh call, `data` on its
    standard input, and return the CompletedProcess (bytes). No connection, no remote program, a timeout or an ssh
    program that a signal ended is a Stop with exit 3; `lost` says what did not happen. A connection can end after the
    remote command finished: the message says so where that is possible."""
    command = [*ssh_program(quiet=quiet), *SSH_OPTIONS, '--', host, remote_command(words, program)]
    late = (f', unless the connection ended after {host} finished the command (artifactr list shows the store of '
            f'{host})')
    try:
        done = subprocess.run(command, input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        why = f'no answer from {host} in {timeout} s; the call is stopped; {lost}{late}'
    except OSError as error:
        why = f'the ssh program did not run ({type(error).__name__}); {lost}'
    else:
        if done.returncode == 255:
            why = f'ssh lost or did not get the connection to {host} (exit 255); {lost}{late}'
        elif done.returncode < 0:
            why = f'a signal ended the ssh program (signal {-done.returncode}); {lost}{late}'
        elif done.returncode == REMOTE_MISSING:
            why = f'{host} has no {program} program on its PATH or in ~/.local/bin; {lost}'
        else:
            return done
        if not quiet:
            sys.stderr.buffer.write(done.stderr)
            sys.stderr.buffer.flush()
    raise Stop(3, f'{why}. To use the store of this computer, run artifactr setup --local, or artifactr --here '
                  '<command> for one call')


def run(name, call):
    """The exit code of `call()`; a Stop prints `<name>: <message>` on standard error and gives its code."""
    try:
        return call()
    except Stop as error:
        print(f'{name}: {error}', file=sys.stderr)
        return error.code
