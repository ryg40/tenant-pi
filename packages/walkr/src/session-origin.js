import { spawnSync } from "node:child_process";
import path from "node:path";

export const REPO_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
// 1 to 100 visible characters; ASCII spaces allowed inside; no control, format, surrogate or other separator characters.
export const HERDR_WORKSPACE = /^(?:[^\p{Cc}\p{Cf}\p{Cs}\p{Z}](?:(?:[^\p{Cc}\p{Cf}\p{Cs}\p{Z}]| ){0,98}[^\p{Cc}\p{Cf}\p{Cs}\p{Z}])?)$/u;

const PROBE_TIMEOUT_MS = 2000;
const PROBE_MAX_BUFFER = 4 * 1024 * 1024;
const REVISION_MAX = 200;

export function isHerdrWorkspace(value) {
  return typeof value === "string" && HERDR_WORKSPACE.test(value);
}

function runReadOnly(command, args, { cwd, env } = {}) {
  try {
    const done = spawnSync(command, args, {
      cwd,
      env,
      stdio: ["ignore", "pipe", "pipe"],
      encoding: "utf8",
      timeout: PROBE_TIMEOUT_MS,
      maxBuffer: PROBE_MAX_BUFFER,
      shell: false,
    });
    return {
      ok: !done.error && done.status === 0,
      missing: done.error?.code === "ENOENT",
      stdout: typeof done.stdout === "string" ? done.stdout : "",
    };
  } catch {
    return { ok: false, missing: false, stdout: "" };
  }
}

function parseJson(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return null;
  try { return JSON.parse(trimmed); } catch { return null; }
}

function repoNameFromCommonDir(commonDir, cwd) {
  const resolved = path.resolve(cwd, commonDir.trim());
  const base = path.basename(resolved);
  const candidate = base === ".git"
    ? path.basename(path.dirname(resolved))
    : base.endsWith(".git")
      ? base.slice(0, -4)
      : base;
  return REPO_NAME.test(candidate) ? candidate : null;
}

function repoNameFromRemoteUrl(url) {
  if (typeof url !== "string") return null;
  const cleaned = url.trim().replace(/[?#].*$/, "").replace(/\/+$/, "");
  if (!cleaned) return null;
  const last = cleaned.split(/[/:]/).pop() ?? "";
  const candidate = last.endsWith(".git") ? last.slice(0, -4) : last;
  return REPO_NAME.test(candidate) ? candidate : null;
}

/**
 * Read the repository name (main checkout or origin remote, not a worktree folder name) and short HEAD commit
 * from the Git repository of `cwd`. Read-only, bounded to 2 s per command; returns null outside Git or on error.
 */
export function detectGitRepo({ cwd = process.cwd(), env = process.env } = {}) {
  const common = runReadOnly("git", ["rev-parse", "--git-common-dir"], { cwd, env });
  if (!common.ok || !common.stdout.trim()) return null;
  let name = repoNameFromCommonDir(common.stdout, cwd);
  if (!name) {
    const remote = runReadOnly("git", ["remote", "get-url", "origin"], { cwd, env });
    if (remote.ok) name = repoNameFromRemoteUrl(remote.stdout);
  }
  if (!name) return null;
  const head = runReadOnly("git", ["rev-parse", "--short", "HEAD"], { cwd, env });
  const revision = head.ok ? head.stdout.trim() : "";
  return revision && revision.length <= REVISION_MAX ? { name, revision } : { name };
}

function detectHerdrCoreWorkspace(terminalId, env) {
  if (!terminalId || terminalId.startsWith("-") || terminalId.includes("/")) return null;
  let listed = runReadOnly("hc", ["ls", "--json"], { env });
  if (listed.missing) listed = runReadOnly("herdr-core", ["ls", "--json"], { env });
  if (!listed.ok) return null;
  const data = parseJson(listed.stdout);
  const terminals = Array.isArray(data?.terminals) ? data.terminals : null;
  if (!terminals) return null;
  const found = terminals.find((entry) => entry && typeof entry === "object" && entry.address === terminalId);
  if (!found) return null;
  const where = typeof found.where === "string"
    ? found.where
    : typeof found.labels?.where === "string"
      ? found.labels.where
      : "";
  if (!where) return null;
  const workspace = where.split(" / ")[0].trim();
  return isHerdrWorkspace(workspace) ? { workspace } : null;
}

function detectHerdr1Workspace(env) {
  if (env.HERDR_ENV !== "1") return null;
  const paneId = env.HERDR_PANE_ID;
  if (typeof paneId !== "string" || !paneId || paneId.startsWith("-")) return null;
  let workspaceId = "";
  const pane = runReadOnly("herdr", ["pane", "get", paneId], { env });
  if (pane.ok) {
    const data = parseJson(pane.stdout);
    if (!data?.error && typeof data?.result?.pane?.workspace_id === "string") {
      workspaceId = data.result.pane.workspace_id;
    }
  }
  if (!workspaceId && typeof env.HERDR_WORKSPACE_ID === "string") {
    workspaceId = env.HERDR_WORKSPACE_ID;
  }
  if (!workspaceId) return null;
  const listed = runReadOnly("herdr", ["workspace", "list"], { env });
  if (!listed.ok) return null;
  const data = parseJson(listed.stdout);
  if (data?.error || !Array.isArray(data?.result?.workspaces)) return null;
  const match = data.result.workspaces.find((entry) => entry && entry.workspace_id === workspaceId);
  if (!match) return null;
  const raw = typeof match.label === "string" && match.label.trim() ? match.label.trim() : workspaceId;
  return isHerdrWorkspace(raw) ? { workspace: raw } : null;
}

/**
 * Read the Herdr workspace label of the calling pane (herdr-core via HC_TERMINAL_ID, else Herdr 1 via HERDR_ENV=1
 * and HERDR_PANE_ID). Read-only, bounded to 2 s per command; returns null outside Herdr or on error.
 */
export function detectHerdrWorkspace({ env = process.env } = {}) {
  const terminalId = env.HC_TERMINAL_ID;
  if (typeof terminalId === "string" && terminalId) {
    const core = detectHerdrCoreWorkspace(terminalId, env);
    if (core) return core;
  }
  return detectHerdr1Workspace(env);
}

/**
 * Fill missing `repo` and `herdr` fields of a create request body. Caller-supplied values always win.
 * Returns `{ body, added }` where `added` lists only the keys filled by this function.
 */
export function fillCreateOrigin(body, { cwd = process.cwd(), env = process.env } = {}) {
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return { body, added: [] };
  }
  const next = { ...body };
  const added = [];
  if (!Object.hasOwn(body, "repo")) {
    const repo = detectGitRepo({ cwd, env });
    if (repo) {
      next.repo = repo;
      added.push("repo");
    }
  }
  if (!Object.hasOwn(body, "herdr")) {
    const herdr = detectHerdrWorkspace({ env });
    if (herdr) {
      next.herdr = herdr;
      added.push("herdr");
    }
  }
  return { body: added.length ? next : body, added };
}

/**
 * Return the CLI-filled origin keys that an older server refused in its `Expected fields ...` INVALID_REQUEST
 * message. Returns an empty array when the message is not an unknown-field refusal or already accepts the keys.
 */
export function unsupportedOriginFields(message, added) {
  if (!Array.isArray(added) || !added.length || typeof message !== "string") return [];
  const match = message.match(/Expected fields ([^.]+)\./);
  if (!match) return [];
  const listed = new Set(match[1].split(/[^A-Za-z0-9_]+/).filter(Boolean));
  return added.filter((key) => !listed.has(key));
}

export function omitFields(body, keys) {
  if (!keys.length) return body;
  const next = { ...body };
  for (const key of keys) delete next[key];
  return next;
}
