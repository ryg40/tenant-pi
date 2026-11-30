import fsSync from "node:fs";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";

const realSetTimeout = globalThis.setTimeout;
const pause = (ms) => new Promise((resolve) => realSetTimeout(resolve, ms));

function isValidPid(pid) {
  return Number.isSafeInteger(pid) && pid > 1 && pid !== process.pid;
}

// On Linux containers or sandboxes where PID 1 does not reap orphaned grandchildren, an exited detached
// server stays in state Z (zombie) and process.kill(pid, 0) still succeeds even though it has ended.
function isZombie(pid) {
  if (process.platform !== "linux") return false;
  try {
    const stat = fsSync.readFileSync(`/proc/${pid}/stat`, "utf8");
    const end = stat.lastIndexOf(")");
    const state = end >= 0 ? stat.slice(end + 1).trimStart()[0] : "";
    return state === "Z" || state === "X" || state === "x";
  } catch (error) {
    return error.code === "ENOENT" || error.code === "ESRCH";
  }
}

function pidAlive(pid) {
  try {
    process.kill(pid, 0);
    return !isZombie(pid);
  } catch (error) {
    if (error.code === "ESRCH") return false;
    if (error.code === "EPERM") return true;
    throw error;
  }
}

async function waitUntilGone(pid, timeoutMs, pollMs) {
  const deadline = Date.now() + timeoutMs;
  while (pidAlive(pid)) {
    if (Date.now() >= deadline) return false;
    await pause(pollMs);
  }
  return true;
}

/**
 * Stop one test-owned process by PID and wait until it exits.
 * Sends SIGTERM first, then SIGKILL to that PID alone if it stays alive past timeoutMs.
 */
export async function stopProcess(pid, { timeoutMs = 3000, killTimeoutMs = 2000, pollMs = 25 } = {}) {
  if (!isValidPid(pid)) throw new RangeError(`Refusing to stop invalid PID: ${String(pid)}`);
  if (!Number.isFinite(timeoutMs) || timeoutMs < 0) throw new RangeError(`Invalid timeoutMs: ${String(timeoutMs)}`);
  if (!Number.isFinite(killTimeoutMs) || killTimeoutMs < 0) throw new RangeError(`Invalid killTimeoutMs: ${String(killTimeoutMs)}`);
  if (!Number.isFinite(pollMs) || pollMs <= 0) throw new RangeError(`Invalid pollMs: ${String(pollMs)}`);
  if (!pidAlive(pid)) return;
  try {
    process.kill(pid, "SIGTERM");
  } catch (error) {
    if (error.code === "ESRCH") return;
    throw error;
  }
  if (await waitUntilGone(pid, timeoutMs, pollMs)) return;
  try {
    process.kill(pid, "SIGKILL");
  } catch (error) {
    if (error.code === "ESRCH") return;
    throw error;
  }
  if (!(await waitUntilGone(pid, killTimeoutMs, pollMs))) {
    throw new Error(`Test process ${pid} did not exit after SIGKILL`);
  }
}

async function readStatePids(stateDir) {
  const pids = new Set();
  try {
    const saved = JSON.parse(await fs.readFile(path.join(stateDir, "server.json"), "utf8"));
    if (isValidPid(saved?.pid)) pids.add(saved.pid);
  } catch {}
  try {
    const lockPid = Number((await fs.readFile(path.join(stateDir, "server.lock"), "utf8")).trim());
    if (isValidPid(lockPid)) pids.add(lockPid);
  } catch {}
  return pids;
}

/**
 * Manage one test scratch directory under a single t.after hook.
 * node:test runs t.after hooks in registration (FIFO) order, so removing a directory in an early hook
 * runs before later hooks close servers or read server.json. This helper runs registered cleanups in
 * reverse (LIFO) order, stops every tracked or stateDir-recorded server process and waits for exit,
 * and removes dir last.
 */
export function useScratchDir(t, dir, { stateDir = null, stopOptions } = {}) {
  if (typeof dir !== "string" || !dir) throw new RangeError("dir must be a nonempty path");
  const cleanups = [];
  const pids = new Set();
  const addCleanup = (fn) => {
    if (typeof fn !== "function") throw new TypeError("cleanup must be a function");
    cleanups.push(fn);
  };
  const addPid = (pid) => {
    if (!isValidPid(pid)) throw new RangeError(`Invalid server PID: ${String(pid)}`);
    pids.add(pid);
    return pid;
  };
  const captureServerPid = async (fromStateDir = stateDir) => {
    if (!fromStateDir) throw new Error("stateDir is required to read server.json");
    const saved = JSON.parse(await fs.readFile(path.join(fromStateDir, "server.json"), "utf8"));
    addPid(saved?.pid);
    return saved;
  };
  const stopTrackedServers = async () => {
    const errors = [];
    if (stateDir) {
      for (const pid of await readStatePids(stateDir)) pids.add(pid);
    }
    for (const pid of pids) {
      try {
        await stopProcess(pid, stopOptions);
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length === 1) throw errors[0];
    if (errors.length > 1) throw new AggregateError(errors, "Failed to stop test server processes");
  };
  t.after(async () => {
    const errors = [];
    for (const fn of [...cleanups].reverse()) {
      try {
        await fn();
      } catch (error) {
        errors.push(error);
      }
    }
    try {
      await stopTrackedServers();
    } catch (error) {
      errors.push(error);
    }
    try {
      await fs.rm(dir, { recursive: true, force: true });
    } catch (error) {
      errors.push(error);
    }
    if (errors.length === 1) throw errors[0];
    if (errors.length > 1) throw new AggregateError(errors, "Scratch directory teardown failed");
  });
  return { dir, stateDir, addCleanup, addPid, captureServerPid, stopTrackedServers };
}

export function request(port, route, { token, method = "GET", body, headers = {}, rawBody } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, path: route, method, headers: {
      ...(token ? { "x-human-review-token": token } : {}),
      ...(body !== undefined || rawBody !== undefined ? { "content-type": "application/json" } : {}), ...headers,
    } }, (res) => {
      const chunks = [];
      res.on("data", (bytes) => chunks.push(bytes));
      res.on("error", reject);
      res.on("end", () => {
        const bytes = Buffer.concat(chunks);
        const text = bytes.toString("utf8");
        let json;
        try { json = JSON.parse(text); } catch {}
        resolve({ status: res.statusCode, headers: res.headers, bytes, text, json });
      });
    });
    req.on("error", reject);
    req.end(rawBody ?? (body === undefined ? undefined : JSON.stringify(body)));
  });
}

// The server resolves its state path at each save, not once, so the variables of listen() stay set until the last open
// server closes. Then each variable gets the value that it had before the first open server. While a server is open,
// process.env holds the fixture values: pass a variable through the env argument of listen(), not with a save and restore of
// your own, because such a restore runs after the close and writes the fixture value back.
let openServers = 0, outerEnv = {};
function setEnv(values) {
  for (const [key, value] of Object.entries(values)) {
    if (!Object.hasOwn(outerEnv, key)) outerEnv[key] = process.env[key];
    if (value === undefined) delete process.env[key]; else process.env[key] = value;
  }
}
function restoreEnv() {
  if (--openServers > 0) return;
  for (const [key, value] of Object.entries(outerEnv)) {
    if (value === undefined) delete process.env[key]; else process.env[key] = value;
  }
  outerEnv = {};
}

export async function listen(t, f, env = {}, options = {}) {
  openServers += 1;
  const base = path.dirname(f.stateDir);
  setEnv({
    HUMAN_REVIEW_STATE_DIR: f.stateDir,
    HUMAN_REVIEW_COMPARE_ROOT: f.compareRoot ?? f.root ?? path.join(base, "walkr", "compare"),
    HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot ?? path.join(base, "walkr", "feedback"),
    HUMAN_REVIEW_HOSTED: undefined,
    ...env,
  });
  let service;
  // Track each request handler; a closed connection does not end a handler that is still writing.
  const handling = new Set();
  try {
    const { createServer } = await import("../src/server.js");
    service = createServer(options);
    const [handler] = service.server.listeners("request");
    service.server.removeListener("request", handler);
    service.server.on("request", (req, res) => {
      const work = Promise.allSettled([handler(req, res)]);
      handling.add(work);
      work.then(() => handling.delete(work));
    });
    await new Promise((resolve, reject) => { service.server.once("error", reject); service.server.listen(0, "127.0.0.1", resolve); });
  } catch (error) {
    service?.dispose();
    restoreEnv();
    throw error;
  }
  const port = service.server.address().port;
  let closed;
  const close = () => closed ??= (async () => {
    try {
      service.dispose();
      service.server.closeAllConnections();
      await new Promise((resolve) => service.server.close(resolve));
      await Promise.all(handling);
    } finally {
      restoreEnv();
    }
  })();
  if (typeof f?.addCleanup === "function") f.addCleanup(close);
  else t.after(close);
  return { ...service, port, close, api: (route, options = {}) => request(port, route, { token: service.token, ...options }) };
}
