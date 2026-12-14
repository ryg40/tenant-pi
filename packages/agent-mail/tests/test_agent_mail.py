"""Tests for packages/agent-mail/agent_mail.py.

Covers:
- Lifecycle state transitions (unread, claimed, answered, closed) and 24-hour claim return.
- Addressing filter (assignee, `for`, `to:all`) and answers back to sender.
- Header builder and refusals for missing or wrong fields.
- Secret guard (kit credential patterns and Betterleaks integration; no override).
- Forgejo adapter against a local fake HTTP server on loopback (never a live tracker).
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

PKG_DIR = Path(__file__).resolve().parents[1]
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

import agent_mail as am  # noqa: E402

SAMPLE_IDENT = {
    "harness": "agy",
    "model": "test-model",
    "host": "host-a",
    "pane": "p1",
    "role": "coordinator",
}


def make_synthetic_token() -> str:
    return "".join(("ghp", "_", "Zx9QwEr7TyUi3OpA", "s5DfGh1JkLz2XcVbNm4Q"))


def make_synthetic_private_key() -> str:
    return "".join(("-----BEGIN ", "RSA ", "PRIVATE ", "KEY-----"))


def make_synthetic_named_secret() -> str:
    return "".join(("api_", "key = ", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8"))


def make_synthetic_jwt() -> str:
    return ".".join(("eyJ" + "hbGciOiJIUzI1NiJ9", "eyJzdWIiOiJ0ZXN0In0", "sig1234567890"))


def make_synthetic_auth_token() -> str:
    return "".join(("tok", "-", "test", "-", "9876543210abcdef"))


class FakeForgejoState:
    """In-memory Forgejo v1 repository state for loopback HTTP tests."""

    def __init__(self, *, owner: str = "team", repo: str = "demo", tokens: dict[str, str] | None = None):
        self.owner = owner
        self.repo = repo
        self.tokens = tokens or {make_synthetic_auth_token(): "alice"}
        self.next_label_id = 10
        self.next_issue_number = 1
        self.next_comment_id = 100
        self.labels: dict[int, dict] = {}
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.writes = 0
        self.clock = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.lock = threading.Lock()

    def now_iso(self) -> str:
        return self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")

    def user_for_header(self, auth_header: str | None) -> str | None:
        if not auth_header or not auth_header.startswith("token "):
            return None
        tok = auth_header[6:].strip()
        return self.tokens.get(tok)

    def seed_fixed_labels(self) -> None:
        for name, color, desc in am.FIXED_LABELS:
            self.add_label(name, color, desc)

    def add_label(self, name: str, color: str, description: str) -> dict:
        lid = self.next_label_id
        self.next_label_id += 1
        lbl = {
            "id": lid,
            "name": name,
            "color": color.lstrip("#"),
            "description": description,
        }
        self.labels[lid] = lbl
        return lbl

    def label_by_name(self, name: str) -> dict | None:
        for lbl in self.labels.values():
            if lbl["name"] == name:
                return lbl
        return None


def start_fake_forgejo(state: FakeForgejoState) -> tuple[ThreadingHTTPServer, str]:
    repo_prefix = f"/api/v1/repos/{state.owner}/{state.repo}"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send_json(self, code: int, payload):
            raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _auth(self) -> str | None:
            user = state.user_for_header(self.headers.get("Authorization"))
            if not user:
                self._send_json(401, {"message": "unauthorized"})
                return None
            return user

        def _read_body(self) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self):
            user = self._auth()
            if not user:
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            with state.lock:
                if path == "/api/v1/user":
                    self._send_json(200, {"id": 1, "login": user})
                    return
                if path == f"{repo_prefix}/labels":
                    page = int(qs.get("page", ["1"])[0])
                    limit = int(qs.get("limit", ["50"])[0])
                    items = list(state.labels.values())
                    start = (page - 1) * limit
                    self._send_json(200, items[start:start + limit])
                    return
                if path == f"{repo_prefix}/issues":
                    want_state = qs.get("state", ["open"])[0]
                    want_labels = [x for x in qs.get("labels", [""])[0].split(",") if x]
                    existing_names = {lbl["name"] for lbl in state.labels.values()}
                    effective_labels = [n for n in want_labels if n in existing_names]
                    page = int(qs.get("page", ["1"])[0])
                    limit = int(qs.get("limit", ["50"])[0])
                    out = []
                    for item in state.issues.values():
                        if want_state != "all" and item["state"] != want_state:
                            continue
                        if effective_labels:
                            names = {l["name"] for l in item["labels"]}
                            if not set(effective_labels).issubset(names):
                                continue
                        out.append(item)
                    start = (page - 1) * limit
                    self._send_json(200, out[start:start + limit])
                    return
                if path.startswith(f"{repo_prefix}/issues/"):
                    rest = path[len(f"{repo_prefix}/issues/"):]
                    parts = rest.split("/")
                    index = int(parts[0])
                    item = state.issues.get(index)
                    if not item:
                        self._send_json(404, {"message": "not found"})
                        return
                    if len(parts) == 1:
                        self._send_json(200, item)
                        return
                    if len(parts) == 2 and parts[1] == "comments":
                        page = int(qs.get("page", ["1"])[0])
                        limit = int(qs.get("limit", ["50"])[0])
                        items = state.comments.get(index, [])
                        start = (page - 1) * limit
                        self._send_json(200, items[start:start + limit])
                        return
            self._send_json(404, {"message": "not found"})

        def do_POST(self):
            user = self._auth()
            if not user:
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            data = self._read_body()
            with state.lock:
                state.writes += 1
                if path == f"{repo_prefix}/labels":
                    lbl = state.add_label(data["name"], data["color"], data.get("description", ""))
                    self._send_json(201, lbl)
                    return
                if path == f"{repo_prefix}/issues":
                    num = state.next_issue_number
                    state.next_issue_number += 1
                    lbls = [state.labels[lid] for lid in data.get("labels", []) if lid in state.labels]
                    assignees = [{"login": login} for login in (data.get("assignees") or [])]
                    ts = state.now_iso()
                    entry = {
                        "number": num,
                        "id": 1000 + num,
                        "state": "open",
                        "title": data["title"],
                        "body": data.get("body", ""),
                        "html_url": f"http://127.0.0.1/{state.owner}/{state.repo}/issues/{num}",
                        "created_at": ts,
                        "updated_at": ts,
                        "closed_at": None,
                        "pull_request": None,
                        "user": {"login": user},
                        "assignee": assignees[0] if assignees else None,
                        "assignees": assignees or None,
                        "labels": lbls,
                    }
                    state.issues[num] = entry
                    state.comments[num] = []
                    self._send_json(201, entry)
                    return
                if path.startswith(f"{repo_prefix}/issues/"):
                    rest = path[len(f"{repo_prefix}/issues/"):]
                    parts = rest.split("/")
                    index = int(parts[0])
                    item = state.issues.get(index)
                    if not item:
                        self._send_json(404, {"message": "not found"})
                        return
                    if len(parts) == 2 and parts[1] == "comments":
                        cid = state.next_comment_id
                        state.next_comment_id += 1
                        ts = state.now_iso()
                        comment = {
                            "id": cid,
                            "body": data["body"],
                            "created_at": ts,
                            "updated_at": ts,
                            "user": {"login": user},
                        }
                        state.comments[index].append(comment)
                        item["updated_at"] = ts
                        self._send_json(201, comment)
                        return
                    if len(parts) == 2 and parts[1] == "labels":
                        existing_ids = {l["id"] for l in item["labels"]}
                        for lid in data.get("labels", []):
                            if lid in state.labels and lid not in existing_ids:
                                item["labels"].append(state.labels[lid])
                                existing_ids.add(lid)
                        item["updated_at"] = state.now_iso()
                        self._send_json(200, item["labels"])
                        return
            self._send_json(404, {"message": "not found"})

        def do_DELETE(self):
            user = self._auth()
            if not user:
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            with state.lock:
                state.writes += 1
                if path.startswith(f"{repo_prefix}/issues/"):
                    rest = path[len(f"{repo_prefix}/issues/"):]
                    parts = rest.split("/")
                    if len(parts) == 3 and parts[1] == "labels":
                        index = int(parts[0])
                        lid = int(parts[2])
                        item = state.issues.get(index)
                        if not item:
                            self._send_json(404, {"message": "not found"})
                            return
                        item["labels"] = [l for l in item["labels"] if l["id"] != lid]
                        item["updated_at"] = state.now_iso()
                        self._send_json(204, None)
                        return
            self._send_json(404, {"message": "not found"})

        def do_PATCH(self):
            user = self._auth()
            if not user:
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            data = self._read_body()
            with state.lock:
                state.writes += 1
                if path.startswith(f"{repo_prefix}/issues/"):
                    index = int(path[len(f"{repo_prefix}/issues/"):])
                    item = state.issues.get(index)
                    if not item:
                        self._send_json(404, {"message": "not found"})
                        return
                    if "state" in data:
                        item["state"] = data["state"]
                        if data["state"] == "closed":
                            item["closed_at"] = state.now_iso()
                    item["updated_at"] = state.now_iso()
                    self._send_json(200, item)
                    return
            self._send_json(404, {"message": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}{repo_prefix}"


def run_cli(
    argv: list[str],
    *,
    env: dict[str, str],
    now: datetime | None = None,
    http: am.HttpCallable | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = am.main(argv, env=env, http=http, now=now)
    return code, out.getvalue(), err.getvalue()


class HeaderBuilderTests(unittest.TestCase):
    def _base_kwargs(self) -> dict:
        return {
            "kind": "finding",
            "summary": "Null check missing on parser exit",
            "for_target": "coordinator@host-b",
            "ref": "topic/demo@a1b2c3d",
            "files": ["packages/demo/app.py:42"],
            "severity": "high",
            "finding": "Parser dereferences None when the list is empty.",
            "evidence": "Reproduced on empty input in unit test.",
            "requested_action": "Add an early return before indexing.",
            "identity": SAMPLE_IDENT,
        }

    def test_valid_message_contains_headers_sections_and_footer(self):
        title, body = am.build_message(**self._base_kwargs())
        self.assertEqual("[agent-mail] finding: Null check missing on parser exit", title)
        headers = am.parse_headers(body)
        self.assertEqual("finding", headers["kind"])
        self.assertEqual("coordinator@host-b", headers["for"])
        self.assertEqual("topic/demo@a1b2c3d", headers["ref"])
        self.assertEqual("packages/demo/app.py:42", headers["files"])
        self.assertEqual("high", headers["severity"])
        self.assertIn("## Finding\n", body)
        self.assertIn("## Evidence\n", body)
        self.assertIn("## Requested action\n", body)
        self.assertIn("harness: agy", body)
        self.assertIn("model: test-model", body)
        self.assertIn("host: host-a", body)
        self.assertIn("pane: p1", body)

    def test_refuses_missing_or_wrong_fields(self):
        bad_cases = [
            {"kind": ""},
            {"kind": "bug"},
            {"summary": ""},
            {"summary": "line1\nline2"},
            {"for_target": "bad target"},
            {"for_target": "@"},
            {"for_target": "coordinator@"},
            {"ref": ""},
            {"ref": "main"},
            {"ref": "main@nothex"},
            {"files": []},
            {"files": ["packages/demo/app.py"]},
            {"files": ["packages/demo/app.py:0"]},
            {"files": ["packages/demo/app.py:20-10"]},
            {"severity": ""},
            {"severity": "critical"},
            {"finding": ""},
            {"evidence": "   "},
            {"requested_action": ""},
        ]
        for override in bad_cases:
            with self.subTest(override=override):
                kw = self._base_kwargs()
                kw.update(override)
                with self.assertRaises(am.AgentMailError) as ctx:
                    am.build_message(**kw)
                self.assertEqual(am.EXIT_USAGE, ctx.exception.code)


class AddressingTests(unittest.TestCase):
    def test_for_matching_variants(self):
        self.assertTrue(am.matches_for(None, role="worker", host="host-a"))
        self.assertTrue(am.matches_for("any", role=None, host="host-a"))
        self.assertTrue(am.matches_for("coordinator", role="coordinator", host="host-a"))
        self.assertFalse(am.matches_for("coordinator", role="worker", host="host-a"))
        self.assertFalse(am.matches_for("coordinator", role=None, host="host-a"))
        self.assertTrue(am.matches_for("host-b", role="worker", host="host-b"))
        self.assertFalse(am.matches_for("host-b", role="worker", host="host-a"))
        self.assertTrue(am.matches_for("@host-b", role=None, host="host-b"))
        self.assertFalse(am.matches_for("@host-b", role="coordinator", host="host-a"))
        self.assertTrue(am.matches_for("coordinator@host-b", role="coordinator", host="host-b"))
        self.assertFalse(am.matches_for("coordinator@host-b", role="worker", host="host-b"))
        self.assertFalse(am.matches_for("coordinator@host-b", role="coordinator", host="host-a"))

    def test_member_matching_assignee_and_to_all(self):
        assigned = {"assignees": [{"login": "bob"}], "labels": [{"name": am.LABEL_CHANNEL}]}
        broadcast = {"assignees": None, "labels": [{"name": am.LABEL_CHANNEL}, {"name": am.LABEL_TO_ALL}]}
        other = {"assignees": [{"login": "carol"}], "labels": [{"name": am.LABEL_CHANNEL}]}
        self.assertTrue(am.matches_member(assigned, "bob"))
        self.assertFalse(am.matches_member(assigned, "alice"))
        self.assertTrue(am.matches_member(broadcast, "alice"))
        self.assertTrue(am.matches_member(broadcast, "bob"))
        self.assertFalse(am.matches_member(other, "bob"))


class SecretGuardTests(unittest.TestCase):
    def _clean_env(self) -> dict[str, str]:
        return {"PATH": ""}

    def test_blocks_credential_patterns_and_names_line(self):
        samples = [
            make_synthetic_token(),
            make_synthetic_private_key(),
            make_synthetic_named_secret(),
            make_synthetic_jwt(),
        ]
        for secret in samples:
            with self.subTest(secret_len=len(secret)):
                body = "line one\nline two\n" + secret + "\nline four\n"
                with self.assertRaises(am.AgentMailError) as ctx:
                    am.enforce_secret_guard(title="clean title", body=body, env=self._clean_env())
                self.assertEqual(am.EXIT_SECRET, ctx.exception.code)
                self.assertIn("body line 3", str(ctx.exception))
                self.assertNotIn(secret, str(ctx.exception))

        title_secret = make_synthetic_token()
        with self.assertRaises(am.AgentMailError) as ctx:
            am.enforce_secret_guard(title="leak " + title_secret, body="clean body\n", env=self._clean_env())
        self.assertEqual(am.EXIT_SECRET, ctx.exception.code)
        self.assertIn("title line 1", str(ctx.exception))
        self.assertNotIn(title_secret, str(ctx.exception))

    def test_credential_patterns_cover_publish_check(self):
        publish_check_path = PKG_DIR.parent.parent / "scripts" / "publish_check.py"
        if not publish_check_path.is_file():
            self.skipTest("not running in a kit checkout")
        spec = importlib.util.spec_from_file_location("_test_publish_check_drift", str(publish_check_path))
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        saved_path = list(sys.path)
        try:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = saved_path
        module_patterns = {rx.pattern for _, rx in am.CREDENTIAL_PATTERNS}
        missing = [rx.pattern for rx in mod.PATTERNS if rx.pattern not in module_patterns]
        self.assertEqual([], missing)

    def test_credential_patterns_cover_dummies_page(self):
        page_path = PKG_DIR.parent / "tenantext" / "skills" / "coordinator-skills" / "dummies" / "scripts" / "page.py"
        if not page_path.is_file():
            self.skipTest("not running in a kit checkout")
        spec = importlib.util.spec_from_file_location("_test_dummies_page_drift", str(page_path))
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        saved_path = list(sys.path)
        try:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = saved_path
        # The regex forms only: an entry of CREDENTIALS is the search method of a compiled pattern, or a function.
        forms = [getattr(found, "__self__", None) for _, found in mod.CREDENTIALS]
        forms = [rx.pattern for rx in forms if hasattr(rx, "pattern")]
        self.assertTrue(forms)
        module_patterns = {rx.pattern for _, rx in am.CREDENTIAL_PATTERNS}
        self.assertEqual([], [pattern for pattern in forms if pattern not in module_patterns])

    def test_clean_draft_passes(self):
        am.enforce_secret_guard(
            title="[agent-mail] finding: Check empty list branch",
            body="kind: finding\nfor: any\n\n## Finding\nNo secrets here.\n",
            env=self._clean_env(),
        )

    def test_betterleaks_binary_finding_blocks_and_names_line(self):
        with tempfile.TemporaryDirectory(prefix="agent-mail-bl-") as tmp:
            fake_bl = Path(tmp) / "fake-betterleaks"
            fake_bl.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "src = sys.argv[-1]\n"
                "print(json.dumps([{'RuleID': 'synthetic-rule', 'File': src + '/body.txt', 'StartLine': 4, 'Secret': 'REDACTED'}]))\n",
                encoding="utf-8",
            )
            fake_bl.chmod(stat.S_IRWXU)
            env = {"BETTERLEAKS_BIN": str(fake_bl)}
            with self.assertRaises(am.AgentMailError) as ctx:
                am.enforce_secret_guard(title="clean", body="a\nb\nc\nd\n", env=env)
            self.assertEqual(am.EXIT_SECRET, ctx.exception.code)
            self.assertIn("body line 4", str(ctx.exception))

    def test_betterleaks_error_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="agent-mail-bl-err-") as tmp:
            fake_bl = Path(tmp) / "broken-betterleaks"
            fake_bl.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
            fake_bl.chmod(stat.S_IRWXU)
            env = {"BETTERLEAKS_BIN": str(fake_bl)}
            with self.assertRaises(am.AgentMailError) as ctx:
                am.enforce_secret_guard(title="clean", body="clean\n", env=env)
            self.assertEqual(am.EXIT_ERROR, ctx.exception.code)


class LocationTests(unittest.TestCase):
    def test_refuses_public_mirror_and_missing_tracker(self):
        mirror_url = "https://" + "github" + ".com/api/v1/repos/owner/repo"
        with self.assertRaises(am.AgentMailError) as ctx:
            am.parse_repo_api(mirror_url)
        self.assertEqual(am.EXIT_USAGE, ctx.exception.code)

        with tempfile.TemporaryDirectory(prefix="agent-mail-nogit-") as tmp:
            with self.assertRaises(am.AgentMailError) as ctx2:
                am.resolve_tracker_api(env={}, cwd=tmp)
            self.assertEqual(am.EXIT_USAGE, ctx2.exception.code)

    def test_trusted_only_check_sends_nothing_to_an_untrusted_git_config_tracker(self):
        calls: list[str] = []

        def recording_http(method, url, headers, body):
            calls.append(method)
            return 200, {"Content-Type": "application/json"}, b"[]"

        with tempfile.TemporaryDirectory(prefix="agent-mail-trust-") as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            subprocess.run(["git", "-C", tmp, "config", "tracker.api",
                            "https://tracker.invalid/api/v1/repos/team/demo"], check=True)
            env = {"GITEA_TOKEN": make_synthetic_auth_token(), "AGENT_MAIL_CACHE_DIR": tmp,
                   "AGENT_MAIL_TRUSTED_HOSTS": "other-host, second-host"}
            argv = ["check", "--one-line", "--trusted-only", "--repo-dir", tmp]
            code, out, _ = run_cli(argv, env=env, http=recording_http)
            self.assertEqual(am.EXIT_USAGE, code)
            self.assertEqual("", out)
            self.assertEqual([], calls)
            # The same host in the list: the check reaches the tracker.
            env["AGENT_MAIL_TRUSTED_HOSTS"] = "other-host,tracker.invalid"
            run_cli(argv, env=env, http=recording_http)
            self.assertNotEqual([], calls)

    def test_redirect_refused_without_forwarding_token(self):
        target_hits: list[str | None] = []

        class TargetHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                target_hits.append(self.headers.get("Authorization"))
                raw = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        target_server = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
        self.addCleanup(target_server.shutdown)
        self.addCleanup(target_server.server_close)
        threading.Thread(target=target_server.serve_forever, daemon=True).start()
        target_url = f"http://127.0.0.1:{target_server.server_address[1]}/api/v1/user"

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", target_url)
                self.send_header("Content-Length", "0")
                self.end_headers()

        redirect_server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        self.addCleanup(redirect_server.shutdown)
        self.addCleanup(redirect_server.server_close)
        threading.Thread(target=redirect_server.serve_forever, daemon=True).start()

        repo_api = f"http://127.0.0.1:{redirect_server.server_address[1]}/api/v1/repos/team/demo"
        auth_value = make_synthetic_auth_token()
        with tempfile.TemporaryDirectory(prefix="agent-mail-redir-") as tmp:
            env = {
                "TRACKER_API": repo_api,
                "GITEA_TOKEN": auth_value,
                "AGENT_MAIL_CACHE_DIR": tmp,
                "PATH": "",
            }
            code, _, err = run_cli(["check", "--no-cache"], env=env)
        self.assertEqual(am.EXIT_ERROR, code)
        self.assertIn("redirected", err)
        self.assertNotIn(auth_value, err)
        self.assertEqual([], target_hits)


class ForgejoLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agent-mail-live-fake-")
        self.addCleanup(self.temp.cleanup)
        self.cache_dir = str(Path(self.temp.name) / "cache")
        self.alice_tok = make_synthetic_auth_token() + "-a"
        self.bob_tok = make_synthetic_auth_token() + "-b"
        self.state = FakeForgejoState(tokens={self.alice_tok: "alice", self.bob_tok: "bob"})
        self.server, self.repo_api = start_fake_forgejo(self.state)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)

    def _env(self, token: str, *, role: str = "coordinator", host: str = "host-a") -> dict[str, str]:
        return {
            "TRACKER_API": self.repo_api,
            "GITEA_TOKEN": token,
            "AGENT_MAIL_CACHE_DIR": self.cache_dir,
            "AGENT_MAIL_ROLE": role,
            "AGENT_MAIL_HOST": host,
            "AGENT_MAIL_HARNESS": "agy",
            "AGENT_MAIL_MODEL": "test-model",
            "AGENT_MAIL_PANE": "p1",
            "PATH": "",
        }

    def _send_args(self, *, post: bool = False, extra: list[str] | None = None) -> list[str]:
        args = [
            "send",
            "--kind", "finding",
            "--summary", "Guard empty input before indexing",
            "--ref", "topic/demo@1234567",
            "--files", "packages/demo/app.py:42",
            "--severity", "high",
            "--finding", "Empty list causes IndexError.",
            "--evidence", "Unit test reproducer failed.",
            "--requested-action", "Check list length first.",
            "--to", "bob",
            "--for", "coordinator@host-b",
        ]
        if post:
            args.append("--post")
        if extra:
            args.extend(extra)
        return args

    def test_labels_missing_before_init_and_init_is_idempotent(self):
        code, out, _ = run_cli(["check"], env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_LABELS_MISSING, code)
        self.assertEqual("labels missing, run init", out.strip())

        code, out, _ = run_cli(self._send_args(post=True), env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_LABELS_MISSING, code)
        self.assertEqual("labels missing, run init", out.strip())

        code, _, _ = run_cli(["init"], env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual(set(am.REQUIRED_LABEL_NAMES), {l["name"] for l in self.state.labels.values()})

        # Running init a second time creates nothing new.
        code, out, _ = run_cli(["init", "--json"], env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual([], json.loads(out)["created"])

    def test_draft_makes_no_tracker_write(self):
        self.state.seed_fixed_labels()
        writes_before = self.state.writes
        code, out, _ = run_cli(self._send_args(post=False), env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual(writes_before, self.state.writes)
        self.assertIn("[agent-mail] finding:", out)

        code, out, _ = run_cli(["reply", "1", "--body", "Owner chose fix now."], env=self._env(self.bob_tok))
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual(writes_before, self.state.writes)
        self.assertIn("Owner chose fix now.", out)

    def test_full_lifecycle_addressing_cache_and_24h_claim_return(self):
        self.state.seed_fixed_labels()
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.state.clock = t0

        # 1. Alice posts message #1 addressed to bob (coordinator@host-b).
        code, out, _ = run_cli(self._send_args(post=True) + ["--json"], env=self._env(self.alice_tok), now=t0)
        self.assertEqual(am.EXIT_OK, code)
        num = json.loads(out)["number"]
        self.assertEqual(1, num)

        # 2. Bob on wrong role or wrong host sees nothing and cannot claim #1.
        code, out, _ = run_cli(["check"], env=self._env(self.bob_tok, role="worker", host="host-b"), now=t0)
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual("", out)

        code, _, _ = run_cli(["claim", "1"], env=self._env(self.bob_tok, role="worker", host="host-b"), now=t0)
        self.assertEqual(am.EXIT_USAGE, code)

        code, out, _ = run_cli(["check"], env=self._env(self.bob_tok, role="coordinator", host="host-a"), now=t0)
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual("", out)

        # 3. Bob as coordinator@host-b sees #1 waiting.
        bob_env = self._env(self.bob_tok, role="coordinator", host="host-b")
        code, out, _ = run_cli(["check", "--json"], env=bob_env, now=t0)
        self.assertEqual(am.EXIT_OK, code)
        data = json.loads(out)
        self.assertEqual([1], [item["number"] for item in data["incoming"]])
        self.assertFalse(data["cached"])

        # 4. Within 5 minutes, check returns cached result.
        code, out, _ = run_cli(["check", "--json"], env=bob_env, now=t0 + timedelta(minutes=2))
        self.assertEqual(am.EXIT_OK, code)
        self.assertTrue(json.loads(out)["cached"])

        # 5. Bob claims #1 -> transitions to mail:claimed, invalidates cache, and hides from check.
        t1 = t0 + timedelta(minutes=3)
        self.state.clock = t1
        code, _, _ = run_cli(["claim", "1"], env=bob_env, now=t1)
        self.assertEqual(am.EXIT_OK, code)
        lbls = {l["name"] for l in self.state.issues[1]["labels"]}
        self.assertIn(am.LABEL_CLAIMED, lbls)
        self.assertNotIn(am.LABEL_UNREAD, lbls)

        code, out, _ = run_cli(["check"], env=bob_env, now=t1 + timedelta(minutes=1))
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual("", out)

        # Claiming again within 24 hours is refused; another member cannot reply while claimed.
        code, _, _ = run_cli(["claim", "1"], env=bob_env, now=t1 + timedelta(hours=12))
        self.assertEqual(am.EXIT_USAGE, code)

        alice_env = self._env(self.alice_tok, role="coordinator", host="host-a")
        code, _, _ = run_cli(
            ["reply", "1", "--body", "Not the claimer.", "--post"],
            env=alice_env,
            now=t1 + timedelta(hours=1),
        )
        self.assertEqual(am.EXIT_USAGE, code)

        # 6. After >24 hours, claim expires: check lists it again as unread and claim allows reclaiming.
        t_expired = t1 + timedelta(hours=24, minutes=1)
        code, out, _ = run_cli(["check", "--no-cache", "--json"], env=bob_env, now=t_expired)
        self.assertEqual(am.EXIT_OK, code)
        incoming = json.loads(out)["incoming"]
        self.assertEqual([1], [item["number"] for item in incoming])

        self.state.clock = t_expired
        code, out, _ = run_cli(["claim", "1", "--json"], env=bob_env, now=t_expired)
        self.assertEqual(am.EXIT_OK, code)
        self.assertTrue(json.loads(out)["reclaimed"])

        # 7. Bob posts reply -> transitions to mail:answered.
        t_reply = t_expired + timedelta(minutes=10)
        self.state.clock = t_reply
        code, _, _ = run_cli(
            ["reply", "1", "--body", "Owner decision: fix now on topic branch.", "--post"],
            env=bob_env,
            now=t_reply,
        )
        self.assertEqual(am.EXIT_OK, code)
        lbls = {l["name"] for l in self.state.issues[1]["labels"]}
        self.assertIn(am.LABEL_ANSWERED, lbls)
        self.assertNotIn(am.LABEL_CLAIMED, lbls)
        self.assertNotIn(am.LABEL_UNREAD, lbls)

        # 8. Alice (creator) sees #1 under answered; Bob cannot close Alice's message.
        code, out, _ = run_cli(["check", "--no-cache", "--json"], env=alice_env, now=t_reply)
        self.assertEqual(am.EXIT_OK, code)
        data = json.loads(out)
        self.assertEqual([1], [item["number"] for item in data["answered"]])
        self.assertEqual([], data["incoming"])

        code, _, _ = run_cli(["close", "1"], env=bob_env, now=t_reply)
        self.assertEqual(am.EXIT_USAGE, code)

        # 9. Alice closes #1 -> state closed, check prints nothing.
        code, _, _ = run_cli(["close", "1"], env=alice_env, now=t_reply)
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual("closed", self.state.issues[1]["state"])

        code, out, _ = run_cli(["check"], env=alice_env, now=t_reply)
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual("", out)

    def test_to_all_reaches_every_member_and_secret_blocks_send_and_reply(self):
        self.state.seed_fixed_labels()
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.state.clock = t0
        alice_env = self._env(self.alice_tok)
        bob_env = self._env(self.bob_tok)

        # Send with --to-all and no --to.
        args = [
            "send",
            "--kind", "fyi",
            "--summary", "Shared config format changed",
            "--ref", "main@abcdef1",
            "--files", "packages/demo/config.py:10",
            "--severity", "info",
            "--finding", "Schema key renamed.",
            "--evidence", "Updated parser tests.",
            "--requested-action", "Pull before next run.",
            "--to-all",
            "--post",
        ]
        code, _, _ = run_cli(args, env=alice_env, now=t0)
        self.assertEqual(am.EXIT_OK, code)

        code, out, _ = run_cli(["check", "--json"], env=bob_env, now=t0)
        self.assertEqual(am.EXIT_OK, code)
        self.assertEqual([1], [item["number"] for item in json.loads(out)["incoming"]])

        # Secret in send stops with EXIT_SECRET and writes nothing.
        writes_before = self.state.writes
        secret_args = list(args)
        idx = secret_args.index("Updated parser tests.")
        secret_args[idx] = "Leak: " + make_synthetic_token()
        code, _, err = run_cli(secret_args, env=alice_env, now=t0)
        self.assertEqual(am.EXIT_SECRET, code)
        self.assertEqual(writes_before, self.state.writes)
        self.assertIn("line ", err)

        # Secret in reply stops with EXIT_SECRET and writes nothing.
        code, _, err = run_cli(
            ["reply", "1", "--body", "Secret: " + make_synthetic_token(), "--post"],
            env=bob_env,
            now=t0,
        )
        self.assertEqual(am.EXIT_SECRET, code)
        self.assertEqual(writes_before, self.state.writes)
        self.assertIn("line ", err)

    def test_claim_refuses_a_value_that_breaks_the_claim_line_with_no_write(self):
        self.state.seed_fixed_labels()
        # `for: any`: the addressing filter passes each value, so only the claim check refuses it.
        code, _, _ = run_cli(self._send_args(post=True, extra=["--for", "any"]), env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_OK, code)
        bob_env = self._env(self.bob_tok, role="coordinator", host="host-b")
        writes_before = self.state.writes
        for flag, value in (("--role", "coord)inator"), ("--role", "a@b"), ("--host", "host b"),
                            ("--host", "host,b"), ("--pane", "p)1"), ("--pane", "p" * 81)):
            with self.subTest(flag=flag, value=value):
                code, _, _ = run_cli(["claim", "1", flag, value], env=bob_env)
                self.assertEqual(am.EXIT_USAGE, code)
                self.assertEqual(writes_before, self.state.writes)

    def test_reply_from_a_member_who_is_not_addressed_is_refused_with_no_write(self):
        self.state.seed_fixed_labels()
        carol_tok = make_synthetic_auth_token() + "-c"
        self.state.tokens[carol_tok] = "carol"
        # The entry goes to bob and nobody claims it.
        code, _, _ = run_cli(self._send_args(post=True), env=self._env(self.alice_tok))
        self.assertEqual(am.EXIT_OK, code)
        writes_before = self.state.writes
        code, _, _ = run_cli(["reply", "1", "--body", "Not addressed.", "--post"],
                             env=self._env(carol_tok, role="coordinator", host="host-b"))
        self.assertEqual(am.EXIT_USAGE, code)
        self.assertEqual(writes_before, self.state.writes)

    def test_claim_race_older_comment_wins(self):
        self.state.seed_fixed_labels()
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.state.clock = t0
        alice_env = self._env(self.alice_tok, role="coordinator", host="host-a")
        bob_env = self._env(self.bob_tok, role="coordinator", host="host-b")

        args = [
            "send",
            "--kind", "question",
            "--summary", "Shared task for first claimer",
            "--ref", "main@abcdef1",
            "--files", "packages/demo/app.py:12",
            "--severity", "medium",
            "--finding", "Two claimers race for ownership.",
            "--evidence", "Simulated concurrent claim.",
            "--requested-action", "First claim comment wins.",
            "--to-all",
            "--post",
        ]
        code, _, _ = run_cli(args, env=alice_env, now=t0)
        self.assertEqual(am.EXIT_OK, code)

        alice_result: list[int] = []
        raced = False

        def racing_http(method, url, headers, body):
            nonlocal raced
            path_tail = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
            if not raced and method == "POST" and path_tail == "comments":
                raced = True
                a_code, _, _ = run_cli(["claim", "1"], env=alice_env, now=t0)
                alice_result.append(a_code)
            return am.default_http(method, url, headers, body)

        bob_code, _, bob_err = run_cli(["claim", "1"], env=bob_env, now=t0, http=racing_http)
        self.assertEqual([am.EXIT_OK], alice_result)
        self.assertEqual(am.EXIT_USAGE, bob_code)
        self.assertIn("claimed by alice", bob_err)
        self.assertEqual(2, len(self.state.comments[1]))


if __name__ == "__main__":
    unittest.main()
