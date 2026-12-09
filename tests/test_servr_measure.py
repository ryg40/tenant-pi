"""scripts/servr_measure.py against a scratch server that records each request: GET only, and never /walkr, a path
below /walkr, /logout or another path of STATE_PATHS (the block list of the phone profiler of the full edition too, when present), also when the
pages and the scripts link them."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'servr_measure.py'
sys.path.insert(0, str(SCRIPT.parent))
from servr_measure import STATE_PATHS  # noqa: E402

PAGE = ('<link rel="stylesheet" href="/walkr/theme"><script type="module" src="/static/app"></script>'
        '<img src="/walkr"><script src="/logout"></script><link rel="stylesheet" href="/static/../walkr/style">'
        '<a href="/chat/t/t1a">thread</a><form method="post" action="/static/app"></form>'
        + ''.join(f'<script src="{path}x"></script>' for path in STATE_PATHS))
FILES = {
    '/static/app': 'import "/walkr/one";\nimport b from "./next";\nexport * from "/logout";\nimport("/walkr/two");\n',
    '/static/next': 'import "../walkr/three";\nimport "./app";\n',
}


class Recorder(BaseHTTPRequestHandler):
    def answer(self):
        self.server.seen.append((self.command, self.path))
        body = FILES.get(self.path, PAGE).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/javascript' if self.path in FILES else 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = answer

    def log_message(self, *args):
        pass


class MeasureTests(unittest.TestCase):
    def test_only_gets_and_never_walkr_or_logout(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Recorder)
        server.seen = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as temp:
            token = Path(temp) / 'cli-token'
            token.write_text('scratch-marker\n', encoding='ascii')
            command = [sys.executable, str(SCRIPT), '--port', str(server.server_address[1]), '--token-file', str(token)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
            token.write_text('scratch-marker\r\nX-Injected: 1\n', encoding='ascii')
            self.assertEqual(2, subprocess.run(command, capture_output=True, timeout=120).returncode)
        self.assertEqual(0, result.returncode, result.stderr)
        paths = [path for _, path in server.seen]
        self.assertGreater(paths.count('/static/next'), 0)
        self.assertEqual({'GET'}, {method for method, _ in server.seen})
        self.assertTrue({'/walkr', '/logout'} <= set(STATE_PATHS))
        for path in paths:
            self.assertFalse(path == '/walkr' or path.startswith(('/walkr/', '/logout') + STATE_PATHS), path)


if __name__ == '__main__':
    unittest.main()
