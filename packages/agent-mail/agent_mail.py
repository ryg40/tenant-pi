#!/usr/bin/env python3
"""Agent mail CLI and Forgejo tracker adapter.

Team agents exchange structured findings, questions, handoffs and notices
through the private development tracker named by TRACKER_API or
`git config tracker.api`. Python 3.11+ standard library only.

Subcommands:
    check   List waiting incoming mail and answered mail created by this member.
            Uses a 5-minute cache outside the repository; prints nothing when
            nothing waits. Hooks pass --role so role-addressed mail matches.
    send    Build and secret-scan a message. Defaults to --draft (no write);
            pass --post only after owner approval.
    claim   Claim an unread (or >24h expired-claim) message with a comment.
    reply   Build and secret-scan a reply. Defaults to --draft (no write);
            pass --post only after owner approval.
    close   Close an agent-mail entry created by this member.
    init    Create the five fixed agent-mail labels once per repository.

Exit codes:
    0  Success (including `check` with no waiting mail)
    1  Tracker, network, or runtime error
    2  Usage, configuration, validation, or state refusal
    3  Secret guard blocked the draft (no override)
    4  Required labels missing (`labels missing, run init`)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

# Keep package folders free of __pycache__ directories.
sys.dont_write_bytecode = True

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_SECRET = 3
EXIT_LABELS_MISSING = 4

KINDS = ("finding", "question", "handoff", "fyi")
SEVERITIES = ("high", "medium", "low", "info")
KNOWN_ROLES = frozenset(("coordinator", "researcher", "scout", "worker", "reviewer"))

LABEL_CHANNEL = "agent-mail"
LABEL_UNREAD = "mail:unread"
LABEL_CLAIMED = "mail:claimed"
LABEL_ANSWERED = "mail:answered"
LABEL_TO_ALL = "to:all"

FIXED_LABELS: tuple[tuple[str, str, str], ...] = (
    (LABEL_CHANNEL, "#0052cc", "Agent mail message between team agents"),
    (LABEL_UNREAD, "#d93f0b", "Agent mail state: unread and waiting for a reader"),
    (LABEL_CLAIMED, "#fbca04", "Agent mail state: claimed by a reader agent"),
    (LABEL_ANSWERED, "#0e8a16", "Agent mail state: answered with an owner decision"),
    (LABEL_TO_ALL, "#5319e7", "Agent mail addressing: for every team member"),
)
REQUIRED_LABEL_NAMES: tuple[str, ...] = tuple(name for name, _, _ in FIXED_LABELS)

DEFAULT_CACHE_TTL = 300
CLAIM_EXPIRY = timedelta(hours=24)
# The longest pane value that a claim line carries; a longer pane is refused, never cut.
CLAIM_PANE_MAX = 80
# A claim value (role, host, pane) must not hold a character that ends or splits the claim line.
_CLAIM_VALUE_BAD_RE = re.compile(r"[\s(),@]")
DEFAULT_PAGE_SIZE = 50
DEFAULT_MAX_PAGES = 50
DEFAULT_TIMEOUT = 20

PUBLIC_MIRROR_HOSTS = frozenset(("github.com", "www.github.com", "api.github.com"))
LOOPBACK_HOSTS = frozenset(("127.0.0.1", "::1", "localhost"))

_REF_RE = re.compile(r"^([^\s@]+)(?:@|\s+)([0-9a-fA-F]{7,40})$")
_FILE_LOC_RE = re.compile(r"^([^\s:,]+):([1-9][0-9]*)(?:-([1-9][0-9]*))?$")
_FOR_TARGET_RE = re.compile(r"^[A-Za-z0-9_.-]*(?:@[A-Za-z0-9_.-]+)?$")
_HEADER_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*)$")
_REPO_API_RE = re.compile(r"^(.*?/api/v1)/repos/([^/]+)/([^/]+)$")
_CLAIM_LINE_RE = re.compile(
    r"^Claimed: (?P<login>\S+) \((?P<role>[^@\s(),]+)@(?P<host>[^@\s(),]+), pane (?P<pane>[^\r\n)]+)\)(?:\r?\n|$)"
)

# Union of scripts/publish_check.py PATTERNS, dummies page.py CREDENTIALS forms,
# and common token prefixes. Parts split literals so self-scans stay clean.
CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----")),
    ("named credential (publish)", re.compile(
        r"(?i)(?:api[_-]?key|bear" + r"er|tok" + r"en|pass" + r"word)\s*[:=]\s*['\"]?[A-Za-z0-9_./+-]{20,}")),
    ("private key", re.compile("-----BEGIN [A-Z ]*" + "PRIVATE " + "KEY-----")),
    ("named credential", re.compile(
        r"(?i)(?:api[_-]?key|apikey|bear" + r"er|tok" + r"en|pass" + r"word|passwd|passphrase|secret)"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+-]{16,}")),
    ("URL with a password", re.compile(r"://[^/\s:@]+:(?![<$*{\[%])[^/\s@]{4,}@")),
    ("JSON Web Token", re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("authorization header (Basic or Bearer)", re.compile(
        r"(?i)authorization:\s*(?:basic|bear" + r"er)\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("authorization header", re.compile(
        r"(?i)authorization:\s*(?:basic|bear" + r"er|tok" + r"en)\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("token form", re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}"
        r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|hvs\.[A-Za-z0-9_-]{20,})")),
)

HttpCallable = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]


class AgentMailError(Exception):
    """Structured error carrying an exit code."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class TrackerError(AgentMailError):
    """Error raised by a tracker adapter."""

    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(code, message)


def _one_line(value: Any, limit: int = 200) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _redact(text: str, secrets: list[str | None]) -> str:
    result = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            result = result.replace(secret, "[redacted]")
    return result


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _short_host(name: str | None) -> str:
    cleaned = _one_line(name or "", 120).strip()
    if not cleaned:
        return "unknown"
    return cleaned.split(".", 1)[0]


# ---------------------------------------------------------------------------
# Location & configuration (tracker contract: docs/agents/issue-tracker.md)
# ---------------------------------------------------------------------------

def _git_output(args: list[str], cwd: Path | str | None = None) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.strip()


def _origin_is_public_mirror(cwd: Path | str | None = None) -> bool:
    remote = _git_output(["remote", "get-url", "origin"], cwd=cwd)
    if not remote:
        return False
    if "://" in remote:
        host = (urllib.parse.urlsplit(remote).hostname or "").lower()
        return host in PUBLIC_MIRROR_HOSTS
    if "@" in remote and ":" in remote:
        host = remote.split("@", 1)[1].split(":", 1)[0].lower()
        return host in PUBLIC_MIRROR_HOSTS
    return False


def parse_repo_api(api_url: str) -> tuple[str, str, str, str]:
    """Validate and split a repository tracker API URL.

    Returns `(repo_api, api_root, owner, repo)`.
    Refuses public mirrors, credential-bearing URLs, and non-HTTPS remote URLs.
    """
    raw = (api_url or "").strip().rstrip("/")
    if not raw:
        raise AgentMailError(
            EXIT_USAGE,
            "no development tracker configured (set TRACKER_API or git config tracker.api)",
        )
    parts = urllib.parse.urlsplit(raw)
    host = (parts.hostname or "").lower()
    if not host or parts.username or parts.password:
        raise AgentMailError(EXIT_USAGE, "TRACKER_API must be a credential-free URL")
    if host in PUBLIC_MIRROR_HOSTS:
        raise AgentMailError(
            EXIT_USAGE,
            "refused public mirror or unsupported GitHub tracker (Forgejo adapter only)",
        )
    if parts.scheme == "http":
        if host not in LOOPBACK_HOSTS:
            raise AgentMailError(EXIT_USAGE, "TRACKER_API must use HTTPS for non-loopback hosts")
    elif parts.scheme != "https":
        raise AgentMailError(EXIT_USAGE, "TRACKER_API must use HTTPS")

    match = _REPO_API_RE.fullmatch(raw)
    if not match:
        raise AgentMailError(
            EXIT_USAGE,
            "TRACKER_API must end with /api/v1/repos/<owner>/<repo>",
        )
    api_root, owner, repo = match.group(1), match.group(2), match.group(3)
    return raw, api_root, owner, repo


def trusted_hosts(env: dict[str, str]) -> frozenset[str]:
    """The host names of AGENT_MAIL_TRUSTED_HOSTS, separated by commas, in lower case."""
    raw = env.get("AGENT_MAIL_TRUSTED_HOSTS") or ""
    return frozenset(name.strip().lower().rstrip(".") for name in raw.split(",") if name.strip())


def resolve_tracker_api(
    env: dict[str, str] | None = None,
    cwd: Path | str | None = None,
    *,
    trusted_only: bool = False,
) -> tuple[str, str, str, str]:
    """Resolve TRACKER_API, else `git config --get tracker.api`.

    With trusted_only (the hooks), a tracker from `git config` must have a host of AGENT_MAIL_TRUSTED_HOSTS, else
    EXIT_USAGE before any request: a repository folder cannot send the token to a host that the member did not name.
    """
    env = os.environ if env is None else env
    raw = (env.get("TRACKER_API") or "").strip()
    if not raw:
        raw = (_git_output(["config", "--get", "tracker.api"], cwd=cwd) or "").strip()
        if raw and trusted_only:
            host = (urllib.parse.urlsplit(raw).hostname or "").lower().rstrip(".")
            if not host or host not in trusted_hosts(env):
                raise AgentMailError(
                    EXIT_USAGE,
                    "tracker host of git config tracker.api is not in AGENT_MAIL_TRUSTED_HOSTS",
                )
    if not raw:
        if _origin_is_public_mirror(cwd=cwd):
            raise AgentMailError(
                EXIT_USAGE,
                "refused public mirror: no development tracker configured (set TRACKER_API or git config tracker.api)",
            )
        raise AgentMailError(
            EXIT_USAGE,
            "no development tracker configured (set TRACKER_API or git config tracker.api)",
        )
    return parse_repo_api(raw)


def resolve_token(env: dict[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    token = (env.get("GITEA_TOKEN") or "").strip()
    if not token:
        raise AgentMailError(EXIT_USAGE, "GITEA_TOKEN is not set")
    return token


# ---------------------------------------------------------------------------
# Forgejo tracker adapter
# ---------------------------------------------------------------------------

class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse every HTTP redirect so auth tokens never follow a 3xx target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def default_http(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    handlers: list[Any] = [_NoRedirectHandler()]
    if host in LOOPBACK_HOSTS:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            resp_headers = {k.lower(): v for k, v in response.headers.items()}
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        resp_headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        raw = exc.read() or b""
    except (urllib.error.URLError, OSError) as exc:
        raise TrackerError("tracker network error: %s" % _one_line(getattr(exc, "reason", exc), 180)) from None
    if 300 <= status < 400:
        raise TrackerError("tracker redirected; fix TRACKER_API")
    return status, resp_headers, raw


class ForgejoAdapter:
    """Forgejo / Gitea v1 tracker adapter following docs/agents/issue-tracker.md."""

    def __init__(
        self,
        repo_api: str,
        token: str,
        *,
        http: HttpCallable | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        max_pages: int = DEFAULT_MAX_PAGES,
    ):
        self.repo_api, self.api_root, self.owner, self.repo = parse_repo_api(repo_api)
        self._token = token
        self._http = http or default_http
        self.page_size = page_size
        self.max_pages = max_pages

    def _request_json_with_headers(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> tuple[Any, dict[str, str]]:
        headers = {"Authorization": "token " + self._token, "Accept": "application/json"}
        body: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            status, resp_headers, raw = self._http(method, url, headers, body)
        except TrackerError as exc:
            raise TrackerError(_redact(str(exc), [self._token]), exc.code) from None
        except Exception as exc:  # noqa: BLE001
            raise TrackerError(_redact("tracker request failed: %s" % _one_line(exc, 180), [self._token])) from None

        if 300 <= status < 400:
            raise TrackerError("tracker redirected; fix TRACKER_API")
        if status not in expected:
            detail = self._error_detail(raw)
            msg = f"tracker {method} returned HTTP {status}" + (f": {detail}" if detail else "")
            raise TrackerError(_redact(msg, [self._token]))

        if status == 204 or not raw:
            return None, resp_headers
        try:
            return json.loads(raw.decode("utf-8")), resp_headers
        except (ValueError, UnicodeDecodeError) as exc:
            raise TrackerError("tracker returned invalid JSON: %s" % type(exc).__name__) from None

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> Any:
        data, _ = self._request_json_with_headers(method, url, payload=payload, expected=expected)
        return data

    @staticmethod
    def _error_detail(raw: bytes) -> str:
        try:
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
                return _one_line(parsed["message"], 160)
        except (ValueError, UnicodeDecodeError):
            pass
        return ""

    def _paginate(self, base_path: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        for page in range(1, self.max_pages + 1):
            query = dict(params or {})
            query["limit"] = str(self.page_size)
            query["page"] = str(page)
            url = f"{base_path}?{urllib.parse.urlencode(query)}"
            data, resp_headers = self._request_json_with_headers("GET", url, expected=(200,))
            if not isinstance(data, list):
                raise TrackerError("tracker returned an unexpected list response")
            if not data:
                break
            collected.extend(item for item in data if isinstance(item, dict))
            total_raw = resp_headers.get("x-total-count")
            if total_raw is not None and total_raw.isdigit() and len(collected) >= int(total_raw):
                break
            if total_raw is None and len(data) < self.page_size:
                break
        return collected

    def current_user(self) -> str:
        data = self._request_json("GET", f"{self.api_root}/user", expected=(200,))
        if not isinstance(data, dict) or not isinstance(data.get("login"), str) or not data["login"].strip():
            raise TrackerError("tracker /user response has no login")
        return data["login"].strip()

    def list_labels(self) -> list[dict[str, Any]]:
        return self._paginate(f"{self.repo_api}/labels")

    def create_label(self, name: str, color: str, description: str) -> dict[str, Any]:
        payload = {"name": name, "color": color, "description": description}
        data = self._request_json("POST", f"{self.repo_api}/labels", payload, expected=(200, 201))
        if not isinstance(data, dict):
            raise TrackerError("tracker label create returned an unexpected body")
        return data

    def list_issues(self, *, state: str = "open", labels: list[str] | None = None) -> list[dict[str, Any]]:
        params: dict[str, str] = {"state": state, "type": "issues"}
        if labels:
            params["labels"] = ",".join(labels)
        items = self._paginate(f"{self.repo_api}/issues", params)
        required = set(labels or ())
        filtered: list[dict[str, Any]] = []
        for item in items:
            if item.get("pull_request"):
                continue
            item_labels = issue_label_names(item)
            if required and not required.issubset(item_labels):
                continue
            filtered.append(item)
        return filtered

    def get_issue(self, index: int) -> dict[str, Any]:
        data = self._request_json("GET", f"{self.repo_api}/issues/{index}", expected=(200,))
        if not isinstance(data, dict):
            raise TrackerError("tracker entry response is not an object")
        return data

    def list_comments(self, index: int) -> list[dict[str, Any]]:
        return self._paginate(f"{self.repo_api}/issues/{index}/comments")

    def create_issue(
        self,
        *,
        title: str,
        body: str,
        label_ids: list[int],
        assignees: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "body": body, "labels": list(label_ids)}
        if assignees:
            payload["assignees"] = list(assignees)
        data = self._request_json("POST", f"{self.repo_api}/issues", payload, expected=(200, 201))
        if not isinstance(data, dict):
            raise TrackerError("tracker create returned an unexpected body")
        return data

    def create_comment(self, index: int, body: str) -> dict[str, Any]:
        data = self._request_json("POST", f"{self.repo_api}/issues/{index}/comments", {"body": body}, expected=(200, 201))
        if not isinstance(data, dict):
            raise TrackerError("tracker comment create returned an unexpected body")
        return data

    def add_labels(self, index: int, label_ids: list[int]) -> list[dict[str, Any]]:
        data = self._request_json("POST", f"{self.repo_api}/issues/{index}/labels", {"labels": list(label_ids)}, expected=(200, 201))
        return data if isinstance(data, list) else []

    def remove_label(self, index: int, label_id: int) -> None:
        self._request_json("DELETE", f"{self.repo_api}/issues/{index}/labels/{label_id}", expected=(200, 204, 404))

    def close_issue(self, index: int) -> dict[str, Any]:
        data = self._request_json("PATCH", f"{self.repo_api}/issues/{index}", {"state": "closed"}, expected=(200, 201))
        if not isinstance(data, dict):
            raise TrackerError("tracker close returned an unexpected body")
        return data


# ---------------------------------------------------------------------------
# Identity: harness, model, host, pane, role (flags and environment only)
# ---------------------------------------------------------------------------

def _detect_harness(env: dict[str, str]) -> str:
    explicit = (env.get("AGENT_MAIL_HARNESS") or "").strip()
    if explicit:
        return _one_line(explicit, 40)
    marker = (env.get("AI_AGENT") or "").strip().lower()
    in_pi = env.get("PI_CODING_AGENT") == "true"
    in_claude = env.get("CLAUDECODE") == "1"
    in_agy = bool(env.get("ANTIGRAVITY_AGENT"))
    other = marker == "pi" or marker.startswith("claude") or in_pi or in_claude
    if not in_agy or not other:
        if marker == "pi":
            return "pi"
        if marker.startswith("claude"):
            return "claude"
        if in_pi != in_claude:
            return "pi" if in_pi else "claude"
        if in_agy:
            return "agy"
    return "unknown"


def resolve_role_host(
    *,
    role: str | None = None,
    host: str | None = None,
    env: dict[str, str] | None = None,
) -> tuple[str | None, str]:
    """Resolve role and short host from CLI flags and environment only."""
    env = os.environ if env is None else env
    resolved_host = _short_host(host or env.get("AGENT_MAIL_HOST") or socket.gethostname())
    resolved_role: str | None = None
    for candidate in (role, env.get("AGENT_MAIL_ROLE"), env.get("HERDR_ROLE")):
        if isinstance(candidate, str) and candidate.strip():
            resolved_role = _one_line(candidate, 40).lower()
            break
    return resolved_role, resolved_host


def resolve_identity(
    *,
    harness: str | None = None,
    model: str | None = None,
    host: str | None = None,
    pane: str | None = None,
    role: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, str | None]:
    """Resolve harness, model, host, pane and role from flags and environment."""
    env = os.environ if env is None else env

    resolved_harness = _one_line(harness, 40) if harness else _detect_harness(env)

    resolved_model = _one_line(model, 80) if model else ""
    if not resolved_model:
        for var in ("AGENT_MAIL_MODEL", "PI_MODEL", "ANTHROPIC_MODEL", "CLAUDE_MODEL"):
            val = (env.get(var) or "").strip()
            if val:
                resolved_model = _one_line(val, 80)
                break
    if not resolved_model:
        resolved_model = "unknown"

    resolved_role, resolved_host = resolve_role_host(role=role, host=host, env=env)

    # Keep more than CLAIM_PANE_MAX characters, so that `claim` sees and refuses a long pane; the footer cuts at 80.
    resolved_pane = _one_line(pane, 200) if pane else ""
    if not resolved_pane:
        resolved_pane = _one_line(env.get("AGENT_MAIL_PANE"), 200)
    if not resolved_pane:
        for var in ("HC_TERMINAL_ID", "HERDR_PANE_ID", "TMUX_PANE"):
            val = (env.get(var) or "").strip()
            if val:
                resolved_pane = _one_line(val, 200)
                break
    if not resolved_pane:
        resolved_pane = "none"

    return {
        "harness": resolved_harness,
        "model": resolved_model,
        "host": resolved_host,
        "pane": resolved_pane,
        "role": resolved_role,
    }


def format_footer(identity: dict[str, str | None]) -> str:
    return (
        "---\n"
        f"harness: {identity['harness']} | model: {identity['model']} "
        f"| host: {identity['host']} | pane: {_one_line(identity['pane'], 80)}"
    )


# ---------------------------------------------------------------------------
# Message format: header builder, validation and parser
# ---------------------------------------------------------------------------

def validate_for_target(value: str | None) -> str:
    """Validate optional `for` addressing value; empty/None becomes `any`."""
    raw = (value or "").strip()
    if not raw or raw.lower() in ("any", "all", "*"):
        return "any"
    if any(ch.isspace() for ch in raw) or not _FOR_TARGET_RE.fullmatch(raw) or raw == "@":
        raise AgentMailError(
            EXIT_USAGE,
            "invalid `for` value: use role, host, @host, or role@host without spaces",
        )
    if "@" in raw:
        left, right = raw.split("@", 1)
        if not right:
            raise AgentMailError(EXIT_USAGE, "invalid `for` value: missing host after `@`")
        if left and any(ch == "@" for ch in right):
            raise AgentMailError(EXIT_USAGE, "invalid `for` value: at most one `@`")
    return raw


def validate_ref(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        raise AgentMailError(EXIT_USAGE, "missing required field: ref (branch and commit)")
    match = _REF_RE.fullmatch(raw)
    if not match or ".." in match.group(1) or match.group(1).startswith("-"):
        raise AgentMailError(
            EXIT_USAGE,
            "invalid ref: expected `<branch>@<commit>` or `<branch> <commit>` with 7-40 hex digits",
        )
    return f"{match.group(1)}@{match.group(2)}"


def validate_files(values: list[str] | None) -> list[str]:
    if not values:
        raise AgentMailError(EXIT_USAGE, "missing required field: files (path:line)")
    items: list[str] = []
    for raw in values:
        for part in str(raw).split(","):
            entry = part.strip()
            if entry:
                items.append(entry)
    if not items:
        raise AgentMailError(EXIT_USAGE, "missing required field: files (path:line)")
    for entry in items:
        match = _FILE_LOC_RE.fullmatch(entry)
        if not match:
            raise AgentMailError(
                EXIT_USAGE,
                f"invalid files entry `{entry}`: expected `<path>:<line>` or `<path>:<start>-<end>`",
            )
        start = int(match.group(2))
        end = int(match.group(3)) if match.group(3) else start
        if end < start:
            raise AgentMailError(EXIT_USAGE, f"invalid files range `{entry}`: end line before start line")
    return items


def build_message(
    *,
    kind: str | None,
    summary: str | None,
    for_target: str | None,
    ref: str | None,
    files: list[str] | None,
    severity: str | None,
    finding: str | None,
    evidence: str | None,
    requested_action: str | None,
    identity: dict[str, str | None],
) -> tuple[str, str]:
    """Build and validate an agent-mail title and body."""
    clean_kind = (kind or "").strip().lower()
    if not clean_kind:
        raise AgentMailError(EXIT_USAGE, "missing required field: kind")
    if clean_kind not in KINDS:
        raise AgentMailError(EXIT_USAGE, f"invalid kind `{clean_kind}`: expected one of {', '.join(KINDS)}")

    clean_summary = (summary or "").strip()
    if not clean_summary:
        raise AgentMailError(EXIT_USAGE, "missing required field: summary")
    if "\n" in clean_summary or "\r" in clean_summary:
        raise AgentMailError(EXIT_USAGE, "invalid summary: must be a single line")
    if len(clean_summary) > 160:
        raise AgentMailError(EXIT_USAGE, "invalid summary: maximum 160 characters")

    clean_for = validate_for_target(for_target)
    clean_ref = validate_ref(ref)
    clean_files = validate_files(files)

    clean_severity = (severity or "").strip().lower()
    if not clean_severity:
        raise AgentMailError(EXIT_USAGE, "missing required field: severity")
    if clean_severity not in SEVERITIES:
        raise AgentMailError(
            EXIT_USAGE,
            f"invalid severity `{clean_severity}`: expected one of {', '.join(SEVERITIES)}",
        )

    sections: list[tuple[str, str]] = []
    for label, raw_text in (
        ("Finding", finding),
        ("Evidence", evidence),
        ("Requested action", requested_action),
    ):
        text = (raw_text or "").strip()
        if not text:
            raise AgentMailError(EXIT_USAGE, f"missing required section: {label}")
        sections.append((label, text))

    title = f"[agent-mail] {clean_kind}: {clean_summary}"
    header_lines = [
        f"kind: {clean_kind}",
        f"for: {clean_for}",
        f"ref: {clean_ref}",
        f"files: {', '.join(clean_files)}",
        f"severity: {clean_severity}",
    ]
    section_blocks = [f"## {name}\n{content}" for name, content in sections]
    body = "\n".join(header_lines) + "\n\n" + "\n\n".join(section_blocks) + "\n\n" + format_footer(identity) + "\n"
    return title, body


def build_reply_body(body_text: str | None, identity: dict[str, str | None]) -> str:
    text = (body_text or "").strip()
    if not text:
        raise AgentMailError(EXIT_USAGE, "missing required reply body")
    return text + "\n\n" + format_footer(identity) + "\n"


def parse_headers(body: str | None) -> dict[str, str]:
    """Parse leading `key: value` header lines from a message body."""
    headers: dict[str, str] = {}
    if not isinstance(body, str):
        return headers
    for line in body.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped == "---":
            break
        match = _HEADER_LINE_RE.match(stripped)
        if not match:
            break
        headers[match.group(1).lower()] = match.group(2).strip()
    return headers


# ---------------------------------------------------------------------------
# Secret guard (self-contained credential patterns + Betterleaks when installed)
# ---------------------------------------------------------------------------

def _scan_with_patterns(
    label: str,
    text: str,
    live_secret: str | None,
) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    for line_no, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if live_secret and len(live_secret) >= 4 and live_secret in line:
            findings.append((label, line_no, "live GITEA_TOKEN"))
            continue
        for rule_name, pattern in CREDENTIAL_PATTERNS:
            if pattern.search(line):
                findings.append((label, line_no, rule_name))
                break
    return findings


def _resolve_betterleaks_config(env: dict[str, str]) -> Path | None:
    explicit = (env.get("BETTERLEAKS_CONFIG") or env.get("GITLEAKS_CONFIG") or "").strip()
    if explicit:
        cfg = Path(explicit)
        if not cfg.is_file():
            raise AgentMailError(EXIT_ERROR, f"secret scan failed: config `{explicit}` not found")
        return cfg
    beside = Path(__file__).resolve().parent / ".gitleaks.toml"
    return beside if beside.is_file() else None


def _scan_with_betterleaks(
    *,
    title: str | None,
    body: str,
    env: dict[str, str],
) -> list[tuple[str, int, str]]:
    explicit = (env.get("BETTERLEAKS_BIN") or "").strip()
    binary_name = explicit or "betterleaks"
    resolved = shutil.which(binary_name)
    if not resolved:
        if explicit:
            raise AgentMailError(
                EXIT_ERROR,
                f"secret scan failed: BETTERLEAKS_BIN `{explicit}` not found",
            )
        return []

    config_path = _resolve_betterleaks_config(env)
    with tempfile.TemporaryDirectory(prefix="agent-mail-scan-") as tmp:
        os.chmod(tmp, 0o700)
        src_dir = Path(tmp) / "src"
        no_ignore = Path(tmp) / "no-ignore"
        src_dir.mkdir(mode=0o700)
        no_ignore.mkdir(mode=0o700)
        if title is not None:
            (src_dir / "title.txt").write_text(title + "\n", encoding="utf-8")
        (src_dir / "body.txt").write_text(body, encoding="utf-8")

        cmd = [
            resolved,
            "dir",
            "--no-banner",
            "--no-color",
            "--log-level",
            "error",
            "--redact",
            "--exit-code",
            "0",
            "--max-decode-depth",
            "5",
            "--ignore-gitleaks-allow",
            "--gitleaks-ignore-path",
            str(no_ignore),
            "--report-format",
            "json",
            "--report-path",
            "-",
        ]
        if config_path is not None:
            cmd += ["--config", str(config_path)]
        cmd.append(str(src_dir))

        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            raise AgentMailError(EXIT_ERROR, f"secret scan failed: betterleaks error ({type(exc).__name__})") from None

        if done.returncode != 0:
            raise AgentMailError(EXIT_ERROR, f"secret scan failed: betterleaks exited {done.returncode}")

        raw = done.stdout.strip()
        if not raw or raw == "null":
            return []
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise AgentMailError(EXIT_ERROR, f"secret scan failed: invalid betterleaks output ({type(exc).__name__})") from None
        if not isinstance(parsed, list):
            raise AgentMailError(EXIT_ERROR, "secret scan failed: unexpected betterleaks report shape")

        findings: list[tuple[str, int, str]] = []
        seen: set[tuple[str, int, str]] = set()
        for item in parsed:
            if not isinstance(item, dict):
                continue
            file_name = os.path.basename(str(item.get("File") or ""))
            target = "title" if file_name == "title.txt" else "body"
            line_no = int(item.get("StartLine") or 1)
            rule_id = _one_line(item.get("RuleID") or "secret", 80)
            key = (target, line_no, f"betterleaks:{rule_id}")
            if key not in seen:
                seen.add(key)
                findings.append(key)
        return findings


def scan_draft(
    *,
    title: str | None,
    body: str,
    env: dict[str, str] | None = None,
) -> list[tuple[str, int, str]]:
    """Scan title and body with credential patterns and Betterleaks (when installed).

    Returns list of `(target, line_number, rule_name)`. Never returns secret text.
    """
    env = os.environ if env is None else env
    live_secret = (env.get("GITEA_TOKEN") or "").strip() or None
    findings: list[tuple[str, int, str]] = []
    if title is not None:
        findings.extend(_scan_with_patterns("title", title, live_secret))
    findings.extend(_scan_with_patterns("body", body, live_secret))
    findings.extend(_scan_with_betterleaks(title=title, body=body, env=env))
    return findings


def enforce_secret_guard(*, title: str | None, body: str, env: dict[str, str] | None = None) -> None:
    """Stop with EXIT_SECRET if any credential or secret pattern matches. No override."""
    findings = scan_draft(title=title, body=body, env=env)
    if findings:
        parts = [f"{target} line {line} ({rule})" for target, line, rule in findings]
        raise AgentMailError(
            EXIT_SECRET,
            "secret guard blocked draft: " + "; ".join(parts) + " — rewrite the draft (no override)",
        )


# ---------------------------------------------------------------------------
# Lifecycle, labels, addressing and 24-hour claim expiration
# ---------------------------------------------------------------------------

def issue_label_names(issue: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for lbl in issue.get("labels") or ():
        if isinstance(lbl, dict) and isinstance(lbl.get("name"), str):
            names.add(lbl["name"])
    return names


def issue_assignees(issue: dict[str, Any]) -> set[str]:
    logins: set[str] = set()
    for user in issue.get("assignees") or ():
        if isinstance(user, dict) and isinstance(user.get("login"), str):
            logins.add(user["login"].strip().lower())
    single = issue.get("assignee")
    if isinstance(single, dict) and isinstance(single.get("login"), str):
        logins.add(single["login"].strip().lower())
    return logins


def issue_creator(issue: dict[str, Any]) -> str:
    user = issue.get("user")
    if isinstance(user, dict) and isinstance(user.get("login"), str):
        return user["login"].strip()
    return ""


def label_id_map(labels: list[dict[str, Any]]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for item in labels:
        name = item.get("name")
        lid = item.get("id")
        if isinstance(name, str) and isinstance(lid, int):
            mapping[name] = lid
    return mapping


def require_labels(adapter: ForgejoAdapter) -> dict[str, int]:
    mapping = label_id_map(adapter.list_labels())
    missing = [name for name in REQUIRED_LABEL_NAMES if name not in mapping]
    if missing:
        raise AgentMailError(EXIT_LABELS_MISSING, "labels missing, run init")
    return mapping


def matches_member(issue: dict[str, Any], member_login: str) -> bool:
    labels = issue_label_names(issue)
    if LABEL_TO_ALL in labels:
        return True
    return member_login.strip().lower() in issue_assignees(issue)


def matches_for(for_value: str | None, *, role: str | None, host: str | None) -> bool:
    """Evaluate the `for` header against this agent's `(role, host)`."""
    raw = (for_value or "").strip()
    if not raw or raw.lower() in ("any", "all", "*"):
        return True
    target = raw.lower()
    agent_role = (role or "").strip().lower() or None
    agent_host = _short_host(host).lower() if host else None

    if "@" in target:
        target_role, target_host = target.split("@", 1)
        if not target_host:
            return False
        if agent_host != target_host:
            return False
        if not target_role:
            return True
        return agent_role == target_role

    if target in KNOWN_ROLES:
        return agent_role == target
    return agent_host == target or (agent_role is not None and agent_role == target)


def parse_claim_comment(comment: dict[str, Any]) -> dict[str, Any] | None:
    """Parse a comment matching the exact first-line format written by `claim`."""
    body = comment.get("body")
    if not isinstance(body, str):
        return None
    match = _CLAIM_LINE_RE.match(body)
    if not match:
        return None
    ts = parse_timestamp(comment.get("created_at"))
    if ts is None:
        return None
    user = comment.get("user")
    author = (
        user["login"].strip()
        if isinstance(user, dict) and isinstance(user.get("login"), str) and user["login"].strip()
        else ""
    )
    claimed_login = match.group("login")
    if author and author.lower() != claimed_login.lower():
        return None
    cid = comment.get("id")
    return {
        "id": int(cid) if isinstance(cid, int) else 0,
        "login": author or claimed_login,
        "role": match.group("role").lower(),
        "host": _short_host(match.group("host")).lower(),
        "pane": match.group("pane").strip(),
        "created_at": ts,
    }


def active_claim(comments: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any] | None:
    """Return the winning active claim comment, or None if no valid unexpired claim exists.

    Walks valid claim comments in chronological order `(created_at, id)`.
    The oldest claim in an active epoch wins; a claim arriving strictly after
    `CLAIM_EXPIRY` starts a new epoch. With no valid claim comment, returns None.
    """
    claims = [parsed for c in comments if (parsed := parse_claim_comment(c)) is not None]
    if not claims:
        return None
    claims.sort(key=lambda item: (item["created_at"], item["id"]))
    winner = claims[0]
    for candidate in claims[1:]:
        if (candidate["created_at"] - winner["created_at"]) > CLAIM_EXPIRY:
            winner = candidate
    if (_utc_now(now) - winner["created_at"]) > CLAIM_EXPIRY:
        return None
    return winner


def claim_values(identity: dict[str, str | None]) -> tuple[str, str, str]:
    """The role, host and pane of a claim line, or EXIT_USAGE for a value that the line cannot carry.

    A value with white space, `(`, `)`, `,` or `@`, and a pane longer than CLAIM_PANE_MAX, is refused.
    """
    values = (
        ("role", identity.get("role") or "agent"),
        ("host", identity.get("host") or "unknown"),
        ("pane", identity.get("pane") or "none"),
    )
    for name, value in values:
        if _CLAIM_VALUE_BAD_RE.search(value):
            raise AgentMailError(
                EXIT_USAGE,
                f"invalid {name} for a claim: no white space, `(`, `)`, `,` or `@`",
            )
    if len(values[2][1]) > CLAIM_PANE_MAX:
        raise AgentMailError(EXIT_USAGE, f"invalid pane for a claim: more than {CLAIM_PANE_MAX} characters")
    return values[0][1], values[1][1], values[2][1]


def _claim_matches_agent(claim: dict[str, Any], member_login: str, identity: dict[str, str | None]) -> bool:
    if claim["login"].lower() != member_login.strip().lower():
        return False
    try:
        _, _, my_pane = claim_values(identity)
    except AgentMailError:
        # The same rule as `claim`: an identity that no claim line can carry holds no claim.
        return False
    if claim["role"] != "agent":
        my_role = (identity.get("role") or "").strip().lower() or None
        if my_role != claim["role"]:
            return False
    if claim["host"] != "unknown":
        my_host = _short_host(identity.get("host")).lower() if identity.get("host") else "unknown"
        if my_host != claim["host"]:
            return False
    if claim["pane"] != "none" and my_pane != claim["pane"]:
        return False
    return True


def is_claim_expired(comments: list[dict[str, Any]], now: datetime | None = None) -> bool:
    return active_claim(comments, now=now) is None


def effective_state(
    issue: dict[str, Any],
    comments: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """Return one of: closed, answered, claimed, unread_expired, unread, other."""
    if issue.get("state") == "closed":
        return "closed"
    labels = issue_label_names(issue)
    if LABEL_ANSWERED in labels:
        return "answered"
    if LABEL_CLAIMED in labels:
        if comments is not None and is_claim_expired(comments, now=now):
            return "unread_expired"
        return "claimed"
    if LABEL_UNREAD in labels:
        return "unread"
    return "other"


# ---------------------------------------------------------------------------
# 5-minute check cache (outside the repository)
# ---------------------------------------------------------------------------

def cache_dir_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    override = (env.get("AGENT_MAIL_CACHE_DIR") or "").strip()
    if override and os.path.isabs(override):
        return Path(override)
    xdg = (env.get("XDG_CACHE_HOME") or "").strip()
    home_dir = (env.get("HOME") or "").strip()
    base = Path(xdg) if (xdg and os.path.isabs(xdg)) else (Path(home_dir) if home_dir else Path.home()) / ".cache"
    return base / "agent-mail"


def cache_file_path(
    *,
    repo_api: str,
    role: str | None,
    host: str | None,
    token: str,
    env: dict[str, str] | None = None,
) -> Path:
    token_fp = hashlib.sha256(token.encode("utf-8")).hexdigest()
    material = json.dumps([repo_api, role or "", host or "", token_fp], separators=(",", ":"))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return cache_dir_path(env) / f"check-{digest}.json"


def read_cache(path: Path, *, ttl: int, now_ts: float) -> dict[str, Any] | None:
    if ttl <= 0 or path.is_symlink() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    checked_at = data.get("checked_at")
    if not isinstance(checked_at, (int, float)):
        return None
    if (now_ts - float(checked_at)) >= ttl:
        return None
    return data


def write_cache(path: Path, data: dict[str, Any]) -> None:
    if path.is_symlink():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".check-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except OSError:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError:
        pass


def invalidate_cache(repo_api: str, env: dict[str, str] | None = None) -> None:
    directory = cache_dir_path(env)
    if not directory.is_dir() or directory.is_symlink():
        return
    for entry in directory.glob("check-*.json"):
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("repo_api") == repo_api:
                entry.unlink(missing_ok=True)
        except (OSError, ValueError):
            continue


# ---------------------------------------------------------------------------
# Subcommand operations
# ---------------------------------------------------------------------------

def _summarize_issue(issue: dict[str, Any], *, bucket: str, state: str) -> dict[str, Any]:
    headers = parse_headers(issue.get("body"))
    title = _one_line(issue.get("title") or "", 160)
    summary = re.sub(r"^\[agent-mail\]\s*[a-z]+:\s*", "", title, flags=re.IGNORECASE)
    return {
        "bucket": bucket,
        "number": int(issue["number"]),
        "state": state,
        "kind": headers.get("kind") or "unknown",
        "severity": headers.get("severity") or "info",
        "for": headers.get("for") or "any",
        "from": issue_creator(issue) or "unknown",
        "summary": summary,
        "title": title,
        "url": str(issue.get("html_url") or ""),
    }


def do_init(adapter: ForgejoAdapter, *, env: dict[str, str] | None = None) -> dict[str, Any]:
    existing = label_id_map(adapter.list_labels())
    created: list[str] = []
    kept: list[str] = []
    for name, color, description in FIXED_LABELS:
        if name in existing:
            kept.append(name)
        else:
            adapter.create_label(name, color, description)
            created.append(name)
    invalidate_cache(adapter.repo_api, env=env)
    return {"created": created, "existing": kept}


def do_check(
    adapter: ForgejoAdapter,
    *,
    role: str | None,
    host: str | None,
    token: str,
    use_cache: bool = True,
    cache_ttl: int = DEFAULT_CACHE_TTL,
    now: datetime | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    current_dt = _utc_now(now)
    now_ts = current_dt.timestamp()
    cpath = cache_file_path(repo_api=adapter.repo_api, role=role, host=host, token=token, env=env)
    if use_cache:
        cached = read_cache(cpath, ttl=cache_ttl, now_ts=now_ts)
        if cached is not None:
            return dict(cached, role=cached.get("role", role), cached=True)

    labels_map = label_id_map(adapter.list_labels())
    missing = [name for name in REQUIRED_LABEL_NAMES if name not in labels_map]
    if missing:
        record = {
            "version": 1,
            "repo_api": adapter.repo_api,
            "checked_at": now_ts,
            "status": "labels_missing",
            "role": role,
            "missing_labels": missing,
            "incoming": [],
            "answered": [],
        }
        write_cache(cpath, record)
        return dict(record, cached=False)

    me = adapter.current_user()
    open_items = adapter.list_issues(state="open", labels=[LABEL_CHANNEL])

    incoming: list[dict[str, Any]] = []
    answered: list[dict[str, Any]] = []

    for item in open_items:
        lbls = issue_label_names(item)
        creator = issue_creator(item)

        if LABEL_ANSWERED in lbls:
            if creator.lower() == me.lower():
                answered.append(_summarize_issue(item, bucket="answered", state="answered"))
            continue

        if not matches_member(item, me):
            continue

        headers = parse_headers(item.get("body"))
        if not matches_for(headers.get("for"), role=role, host=host):
            continue

        if LABEL_CLAIMED in lbls:
            comments = adapter.list_comments(int(item["number"]))
            if is_claim_expired(comments, now=current_dt):
                incoming.append(_summarize_issue(item, bucket="incoming", state="unread (claim expired)"))
            continue

        if LABEL_UNREAD in lbls:
            incoming.append(_summarize_issue(item, bucket="incoming", state="unread"))

    incoming.sort(key=lambda r: r["number"])
    answered.sort(key=lambda r: r["number"])

    record = {
        "version": 1,
        "repo_api": adapter.repo_api,
        "checked_at": now_ts,
        "status": "ok",
        "user": me,
        "role": role,
        "incoming": incoming,
        "answered": answered,
    }
    write_cache(cpath, record)
    return dict(record, cached=False)


def format_check_output(result: dict[str, Any], *, one_line: bool = False) -> str:
    incoming = result.get("incoming") or []
    answered = result.get("answered") or []
    if not incoming and not answered:
        return ""
    if one_line:
        parts: list[str] = []
        if incoming:
            nums = ", ".join(f"#{item['number']}" for item in incoming)
            parts.append(f"{len(incoming)} unread ({nums})")
        if answered:
            nums = ", ".join(f"#{item['number']}" for item in answered)
            parts.append(f"{len(answered)} answered ({nums})")
        return "agent-mail: " + ", ".join(parts)

    lines: list[str] = []
    for item in incoming:
        suffix = f" ({item['url']})" if item.get("url") else ""
        lines.append(
            f"incoming #{item['number']} [{item['state']}] [{item['kind']}/{item['severity']}] "
            f"from {item['from']}: {item['summary']}{suffix}"
        )
    for item in answered:
        suffix = f" ({item['url']})" if item.get("url") else ""
        lines.append(
            f"answered #{item['number']} [mail:answered] [{item['kind']}/{item['severity']}]: "
            f"{item['summary']}{suffix}"
        )
    return "\n".join(lines)


def do_send(
    *,
    kind: str | None,
    summary: str | None,
    to: list[str] | None,
    to_all: bool,
    for_target: str | None,
    ref: str | None,
    files: list[str] | None,
    severity: str | None,
    finding: str | None,
    evidence: str | None,
    requested_action: str | None,
    identity: dict[str, str | None],
    post: bool,
    adapter_factory: Callable[[], ForgejoAdapter] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    assignees = [login.strip() for login in (to or []) if login and login.strip()]
    if not assignees and not to_all:
        raise AgentMailError(EXIT_USAGE, "missing recipient: specify --to <login> or --to-all")

    title, body = build_message(
        kind=kind,
        summary=summary,
        for_target=for_target,
        ref=ref,
        files=files,
        severity=severity,
        finding=finding,
        evidence=evidence,
        requested_action=requested_action,
        identity=identity,
    )
    enforce_secret_guard(title=title, body=body, env=env)

    label_names = [LABEL_CHANNEL, LABEL_UNREAD]
    if to_all:
        label_names.append(LABEL_TO_ALL)

    if not post:
        return {
            "mode": "draft",
            "title": title,
            "body": body,
            "assignees": assignees,
            "labels": label_names,
        }

    if adapter_factory is None:
        raise AgentMailError(EXIT_ERROR, "internal error: no tracker adapter")
    adapter = adapter_factory()
    labels_map = require_labels(adapter)
    label_ids = [labels_map[name] for name in label_names]
    created = adapter.create_issue(title=title, body=body, label_ids=label_ids, assignees=assignees or None)
    invalidate_cache(adapter.repo_api, env=env)
    return {
        "mode": "posted",
        "number": int(created["number"]),
        "url": str(created.get("html_url") or ""),
        "title": title,
        "assignees": assignees,
        "labels": label_names,
    }


def require_addressed(
    issue: dict[str, Any],
    *,
    index: int,
    member_login: str,
    identity: dict[str, str | None],
) -> None:
    """The addressing rule of `check`: the member (assignee or `to:all`) and the `for` line. Else EXIT_USAGE."""
    if not matches_member(issue, member_login):
        raise AgentMailError(EXIT_USAGE, f"#{index} is not addressed to {member_login}")
    headers = parse_headers(issue.get("body"))
    if not matches_for(headers.get("for"), role=identity.get("role"), host=identity.get("host")):
        target = headers.get("for") or "any"
        raise AgentMailError(EXIT_USAGE, f"#{index} is not addressed to this agent (for: {target})")


def do_claim(
    adapter: ForgejoAdapter,
    *,
    index: int,
    identity: dict[str, str | None],
    note: str | None = None,
    now: datetime | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if index <= 0:
        raise AgentMailError(EXIT_USAGE, "index must be a positive integer")
    # Before any tracker call: a value that breaks the claim line stops the claim with no write.
    who_role, who_host, who_pane = claim_values(identity)
    labels_map = require_labels(adapter)
    issue = adapter.get_issue(index)
    lbls = issue_label_names(issue)
    if LABEL_CHANNEL not in lbls:
        raise AgentMailError(EXIT_USAGE, f"#{index} does not carry `{LABEL_CHANNEL}`")
    if issue.get("state") == "closed":
        raise AgentMailError(EXIT_USAGE, f"#{index} is already closed")
    if LABEL_ANSWERED in lbls:
        raise AgentMailError(EXIT_USAGE, f"#{index} is already `{LABEL_ANSWERED}`")

    me = adapter.current_user()
    require_addressed(issue, index=index, member_login=me, identity=identity)

    reclaimed = False
    if LABEL_CLAIMED in lbls:
        comments = adapter.list_comments(index)
        current = active_claim(comments, now=now)
        if current is not None:
            raise AgentMailError(EXIT_USAGE, f"claimed by {current['login']}")
        reclaimed = True
    elif LABEL_UNREAD not in lbls:
        raise AgentMailError(EXIT_USAGE, f"#{index} has no `{LABEL_UNREAD}` or `{LABEL_CLAIMED}` state label")

    claim_line = f"Claimed: {me} ({who_role}@{who_host}, pane {who_pane})"
    parts = [claim_line]
    if note and note.strip():
        parts.append(note.strip())
    comment_body = "\n\n".join(parts) + "\n\n" + format_footer(identity) + "\n"
    enforce_secret_guard(title=None, body=comment_body, env=env)

    if LABEL_CLAIMED not in lbls:
        adapter.add_labels(index, [labels_map[LABEL_CLAIMED]])
    if LABEL_UNREAD in lbls:
        adapter.remove_label(index, labels_map[LABEL_UNREAD])
    created = adapter.create_comment(index, comment_body)
    after_comments = adapter.list_comments(index)
    invalidate_cache(adapter.repo_api, env=env)

    winner = active_claim(after_comments, now=now)
    my_id = created.get("id")
    if winner is None:
        raise AgentMailError(EXIT_ERROR, f"claim comment not found on #{index}")
    if isinstance(my_id, int) and winner["id"] != my_id:
        raise AgentMailError(EXIT_USAGE, f"claimed by {winner['login']}")
    if not isinstance(my_id, int) and winner["login"].lower() != me.lower():
        raise AgentMailError(EXIT_USAGE, f"claimed by {winner['login']}")
    return {"number": index, "claimer": me, "reclaimed": reclaimed}


def do_reply(
    *,
    index: int,
    body_text: str | None,
    identity: dict[str, str | None],
    post: bool,
    adapter_factory: Callable[[], ForgejoAdapter] | None = None,
    now: datetime | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if index <= 0:
        raise AgentMailError(EXIT_USAGE, "index must be a positive integer")
    reply_body = build_reply_body(body_text, identity)
    enforce_secret_guard(title=None, body=reply_body, env=env)

    if not post:
        return {"mode": "draft", "number": index, "body": reply_body}

    if adapter_factory is None:
        raise AgentMailError(EXIT_ERROR, "internal error: no tracker adapter")
    adapter = adapter_factory()
    labels_map = require_labels(adapter)
    issue = adapter.get_issue(index)
    lbls = issue_label_names(issue)
    if LABEL_CHANNEL not in lbls:
        raise AgentMailError(EXIT_USAGE, f"#{index} does not carry `{LABEL_CHANNEL}`")
    if issue.get("state") == "closed":
        raise AgentMailError(EXIT_USAGE, f"#{index} is already closed")

    # The same addressing rule as `check` and `claim`, before any write.
    me = adapter.current_user()
    require_addressed(issue, index=index, member_login=me, identity=identity)

    if LABEL_CLAIMED in lbls:
        comments = adapter.list_comments(index)
        current_claim = active_claim(comments, now=now)
        if current_claim is not None:
            if not _claim_matches_agent(current_claim, me, identity):
                holder = (
                    f"{current_claim['login']} "
                    f"({current_claim['role']}@{current_claim['host']}, pane {current_claim['pane']})"
                )
                raise AgentMailError(EXIT_USAGE, f"#{index} has an active claim by {holder}")

    adapter.create_comment(index, reply_body)
    if LABEL_ANSWERED not in lbls:
        adapter.add_labels(index, [labels_map[LABEL_ANSWERED]])
    for old_label in (LABEL_UNREAD, LABEL_CLAIMED):
        if old_label in lbls:
            adapter.remove_label(index, labels_map[old_label])
    invalidate_cache(adapter.repo_api, env=env)
    return {"mode": "posted", "number": index, "state": LABEL_ANSWERED}


def do_close(
    adapter: ForgejoAdapter,
    *,
    index: int,
    identity: dict[str, str | None],
    comment: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if index <= 0:
        raise AgentMailError(EXIT_USAGE, "index must be a positive integer")
    issue = adapter.get_issue(index)
    lbls = issue_label_names(issue)
    if LABEL_CHANNEL not in lbls:
        raise AgentMailError(EXIT_USAGE, f"#{index} does not carry `{LABEL_CHANNEL}`")

    me = adapter.current_user()
    creator = issue_creator(issue)
    if not creator:
        raise AgentMailError(EXIT_USAGE, f"cannot close #{index}: creator login is missing")
    if creator.lower() != me.lower():
        raise AgentMailError(EXIT_USAGE, f"only the sender ({creator}) may close #{index}")

    if issue.get("state") == "closed":
        return {"number": index, "state": "already_closed"}

    if comment and comment.strip():
        comment_body = build_reply_body(comment, identity)
        enforce_secret_guard(title=None, body=comment_body, env=env)
        adapter.create_comment(index, comment_body)

    adapter.close_issue(index)
    invalidate_cache(adapter.repo_api, env=env)
    return {"number": index, "state": "closed"}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _add_common_args(parser: argparse.ArgumentParser, *, with_identity: bool = False) -> None:
    parser.add_argument("-C", "--repo-dir", default=None, help="Repository directory for git config lookup")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    if with_identity:
        parser.add_argument("--harness", default=None, help="Override harness name for footer")
        parser.add_argument("--model", default=None, help="Override model name for footer")
        parser.add_argument("--host", default=None, help="Override host name for footer")
        parser.add_argument("--pane", default=None, help="Override pane id for footer")
        parser.add_argument("--role", default=None, help="Override role name")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent_mail.py",
        description="Team agent mail over private repository tracker entries.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check",
        help="Check waiting incoming mail and answered mail",
        description="Check waiting incoming mail and answered mail. Hooks pass --role so role-addressed mail matches.",
    )
    _add_common_args(p_check)
    p_check.add_argument("--role", default=None, help="Agent role for `for` filter (hooks pass --role)")
    p_check.add_argument("--host", default=None, help="Override agent host for `for` filter")
    p_check.add_argument("--no-cache", action="store_true", help="Bypass the 5-minute cache")
    p_check.add_argument("--cache-ttl", type=int, default=DEFAULT_CACHE_TTL, help="Cache TTL in seconds (default 300)")
    p_check.add_argument("--one-line", action="store_true", help="Print one compact summary line when mail waits")
    p_check.add_argument(
        "--trusted-only",
        action="store_true",
        help="Hooks: a tracker from git config tracker.api must have a host of AGENT_MAIL_TRUSTED_HOSTS (exit 2 before any request)",
    )

    p_send = sub.add_parser("send", help="Build, secret-scan, and optionally post a message")
    _add_common_args(p_send, with_identity=True)
    p_send.add_argument("--kind", default=None, help="Message kind: finding, question, handoff, fyi")
    p_send.add_argument("--summary", default=None, help="One-line summary")
    p_send.add_argument("--to", action="append", default=[], help="Recipient member login (repeatable)")
    p_send.add_argument("--to-all", action="store_true", help="Apply label to:all for every member")
    p_send.add_argument("--for", dest="for_target", default=None, help="Optional agent filter: role, host, @host, or role@host")
    p_send.add_argument("--ref", default=None, help="Branch and commit, e.g. main@1234567")
    p_send.add_argument("--files", action="append", default=[], help="File locations as path:line (repeatable or comma-separated)")
    p_send.add_argument("--severity", default=None, help="Severity: high, medium, low, info")
    p_send.add_argument("--finding", default=None, help="Finding section text")
    p_send.add_argument("--evidence", default=None, help="Evidence section text")
    p_send.add_argument("--requested-action", default=None, help="Requested action section text")
    send_mode = p_send.add_mutually_exclusive_group()
    send_mode.add_argument("--draft", action="store_true", help="Build and scan without posting (default)")
    send_mode.add_argument("--post", action="store_true", help="Post after owner approval")

    p_claim = sub.add_parser("claim", help="Claim an unread or expired-claim message")
    _add_common_args(p_claim, with_identity=True)
    p_claim.add_argument("index", type=int, help="Tracker entry number")
    p_claim.add_argument("--note", default=None, help="Optional extra line in the claim comment")

    p_reply = sub.add_parser("reply", help="Build, secret-scan, and optionally post a reply")
    _add_common_args(p_reply, with_identity=True)
    p_reply.add_argument("index", type=int, help="Tracker entry number")
    reply_src = p_reply.add_mutually_exclusive_group()
    reply_src.add_argument("--body", default=None, help="Reply text")
    reply_src.add_argument("--body-file", default=None, help="Read reply text from file (`-` for stdin)")
    reply_mode = p_reply.add_mutually_exclusive_group()
    reply_mode.add_argument("--draft", action="store_true", help="Build and scan without posting (default)")
    reply_mode.add_argument("--post", action="store_true", help="Post after owner approval")

    p_close = sub.add_parser("close", help="Close an agent-mail entry created by this member")
    _add_common_args(p_close, with_identity=True)
    p_close.add_argument("index", type=int, help="Tracker entry number")
    p_close.add_argument("--comment", default=None, help="Optional closing comment")

    p_init = sub.add_parser("init", help="Create the five fixed agent-mail labels")
    _add_common_args(p_init)

    return parser


def _make_adapter(
    env: dict[str, str],
    cwd: Path | str | None,
    http: HttpCallable | None = None,
    *,
    trusted_only: bool = False,
) -> tuple[ForgejoAdapter, str]:
    repo_api, _, _, _ = resolve_tracker_api(env=env, cwd=cwd, trusted_only=trusted_only)
    token = resolve_token(env=env)
    return ForgejoAdapter(repo_api, token, http=http), token


def _read_body_file(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise AgentMailError(EXIT_USAGE, f"cannot read body file: {type(exc).__name__}") from None


def main(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    http: HttpCallable | None = None,
    now: datetime | None = None,
) -> int:
    env = os.environ if env is None else env
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE

    try:
        if args.command == "init":
            adapter, _ = _make_adapter(env, args.repo_dir, http=http)
            result = do_init(adapter, env=env)
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                created = ", ".join(result["created"]) or "none"
                existing = ", ".join(result["existing"]) or "none"
                print(f"init: created [{created}]; existing [{existing}]")
            return EXIT_OK

        if args.command == "check":
            adapter, token = _make_adapter(env, args.repo_dir, http=http, trusted_only=args.trusted_only)
            resolved_role, resolved_host = resolve_role_host(role=args.role, host=args.host, env=env)
            result = do_check(
                adapter,
                role=resolved_role,
                host=resolved_host,
                token=token,
                use_cache=not args.no_cache,
                cache_ttl=args.cache_ttl,
                now=now,
                env=env,
            )
            if result.get("status") == "labels_missing":
                if args.json:
                    print(json.dumps(result, ensure_ascii=False))
                else:
                    print("labels missing, run init")
                return EXIT_LABELS_MISSING
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                text = format_check_output(result, one_line=args.one_line)
                if text:
                    print(text)
            return EXIT_OK

        if args.command == "send":
            ident = resolve_identity(
                harness=args.harness,
                model=args.model,
                host=args.host,
                pane=args.pane,
                role=args.role,
                env=env,
            )
            result = do_send(
                kind=args.kind,
                summary=args.summary,
                to=args.to,
                to_all=args.to_all,
                for_target=args.for_target,
                ref=args.ref,
                files=args.files,
                severity=args.severity,
                finding=args.finding,
                evidence=args.evidence,
                requested_action=args.requested_action,
                identity=ident,
                post=args.post,
                adapter_factory=lambda: _make_adapter(env, args.repo_dir, http=http)[0],
                env=env,
            )
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            elif result["mode"] == "draft":
                to_text = ", ".join(result["assignees"]) if result["assignees"] else "(none; to:all)"
                print(f"DRAFT (not posted; pass --post after owner approval)")
                print(f"To: {to_text}")
                print(f"Labels: {', '.join(result['labels'])}")
                print(f"Title: {result['title']}")
                print()
                print(result["body"], end="")
            else:
                suffix = f" {result['url']}" if result.get("url") else ""
                print(f"posted #{result['number']}{suffix}")
            return EXIT_OK

        if args.command == "claim":
            adapter, _ = _make_adapter(env, args.repo_dir, http=http)
            ident = resolve_identity(
                harness=args.harness,
                model=args.model,
                host=args.host,
                pane=args.pane,
                role=args.role,
                env=env,
            )
            result = do_claim(adapter, index=args.index, identity=ident, note=args.note, now=now, env=env)
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                verb = "reclaimed" if result["reclaimed"] else "claimed"
                print(f"{verb} #{result['number']}")
            return EXIT_OK

        if args.command == "reply":
            ident = resolve_identity(
                harness=args.harness,
                model=args.model,
                host=args.host,
                pane=args.pane,
                role=args.role,
                env=env,
            )
            raw_body = _read_body_file(args.body_file) if args.body_file else args.body
            result = do_reply(
                index=args.index,
                body_text=raw_body,
                identity=ident,
                post=args.post,
                adapter_factory=lambda: _make_adapter(env, args.repo_dir, http=http)[0],
                now=now,
                env=env,
            )
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            elif result["mode"] == "draft":
                print(f"DRAFT REPLY for #{result['number']} (not posted; pass --post after owner approval)")
                print()
                print(result["body"], end="")
            else:
                print(f"replied #{result['number']}")
            return EXIT_OK

        if args.command == "close":
            adapter, _ = _make_adapter(env, args.repo_dir, http=http)
            ident = resolve_identity(
                harness=args.harness,
                model=args.model,
                host=args.host,
                pane=args.pane,
                role=args.role,
                env=env,
            )
            result = do_close(adapter, index=args.index, identity=ident, comment=args.comment, env=env)
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            elif result["state"] == "already_closed":
                print(f"already closed #{result['number']}")
            else:
                print(f"closed #{result['number']}")
            return EXIT_OK

        raise AgentMailError(EXIT_USAGE, f"unknown command: {args.command}")
    except AgentMailError as exc:
        if exc.code == EXIT_LABELS_MISSING:
            print(str(exc))
        else:
            print(f"agent-mail: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
