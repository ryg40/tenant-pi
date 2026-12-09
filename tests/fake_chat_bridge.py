"""A fake chat bridge for tests/test_servr_chat.py: `stream <address>` as the program herdr-chat-bridge, and `list`,
which never ends: it adds its process ID to the file `lists` beside the program and sends nothing.

Each start of `stream` adds the process ID to the file `starts` beside the program, and each line of its input goes to
the file `lines`. The address chooses the behavior: `long` sends one line of the largest size and then one line that is
one byte larger; `stuck` ignores the end of its input and SIGTERM; `fails` writes 200 KB and then a line with control
characters to its stderr and exits with code 3; each other address reads its input to the end and exits with one more
line in the file `ends`.

The program never creates a log file; the test creates each one before Servr starts, so a late write cannot add an
entry to a folder that is being removed."""
import json
import os
from pathlib import Path
import signal
import sys
import time

LINE_BYTES = 262144


def line(size=None, **fields):
    """One line of JSON; with `size`, the line with its end has this number of bytes."""
    raw = json.dumps(fields)
    if size is not None:
        raw = json.dumps({**fields, 'text': 'x' * (size - 1 - len(json.dumps({**fields, 'text': ''})))})
    sys.stdout.write(raw + '\n')
    sys.stdout.flush()


def append(name, data):
    # No O_CREAT: the test creates each log before Servr starts; a late write adds no entry to a folder in removal.
    try:
        fd = os.open(Path(sys.argv[0]).with_name(name), os.O_WRONLY | os.O_APPEND)
    except FileNotFoundError:
        return
    with os.fdopen(fd, 'ab') as file:
        file.write(data)


def note(name):
    append(name, f'{os.getpid()}\n'.encode())


def main():
    if sys.argv[1] == 'list':
        note('lists')
        time.sleep(60)
        return
    address = sys.argv[2]
    if address == 'stuck':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    note('starts')
    line(type='hello', seq=1, address=address)
    if address == 'fails':
        sys.stderr.write('x' * 200000 + '\nfirst\nbridge-marker \x1b[31mred\x07\x9b end\r\n')
        sys.stderr.flush()
        sys.exit(3)
    if address == 'long':
        line(LINE_BYTES, type='message', seq=2)
        line(LINE_BYTES + 1, type='message', seq=3)
    for raw in sys.stdin.buffer:
        append('lines', raw)
    if address == 'stuck':
        time.sleep(30)
    note('ends')


if __name__ == '__main__':
    main()
