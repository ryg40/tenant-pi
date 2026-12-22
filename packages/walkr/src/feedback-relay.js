import { constants } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { execFile, execFileSync } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { setTimeout as pause } from "node:timers/promises";
import { LIMITS, normalizeCreate, sessionName } from "./feedback-store.js";
import { fillCreateOrigin } from "./session-origin.js";
import { syncDir } from "./store-archive.js";
import { hash, inspect, readBytes } from "./store-files.js";

// The renderer queue of a Splice session (docs/feedback.md, "The renderer queue"). One process posts the finished designs
// of all builders to one session and writes the feedback of the owner to numbered files. The folder is the interface:
// a builder never calls Walkr, and a text of the owner only ever goes into a JSON file.

const CLI = fileURLToPath(new URL("./walkr-feedback.js", import.meta.url));
const BUILDER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const COORDINATOR = "coordinator";
const DESIGN = /^([1-9]\d?)(?:-r([2-9]|1\d|20))?\.html$/;
const DELIVERY = /^(\d{4,})(\.read)?\.json$/;
const LOCK = /^lock-([1-9]\d*)\.json$/;
const TEMPORARY = /^\.[0-9a-f-]{36}\.tmp$/;
const JOB_TIMEOUT_S = 1800;
const HEARTBEAT_MS = 20_000;
// The waits between the calls of one request that got no clear answer: about five minutes, then the program ends.
const RETRY_MS = [1, 2, 5, 10, 20, 30, 30, 30, 30, 30, 30, 30, 30].map((s) => s * 1000);
// An answer of the server with one of these codes, or no answer, does not prove what the server saved.
const UNCERTAIN = /^(?:COMMIT_UNCERTAIN|WRITE_FAILED|INTERNAL_ERROR|UNAUTHORIZED|HTTP_\d+)$/;
const PROBE = '<!doctype html><html><body data-part="page"></body></html>';

/** The end of the run. `reason` is one word for the last line. */
class Stop extends Error {
  constructor(reason, message = "") { super(message); this.reason = reason; }
}

const shaped = (value, required, optional = []) => value !== null && typeof value === "object" && !Array.isArray(value)
  && required.every((key) => Object.hasOwn(value, key))
  && Object.keys(value).every((key) => required.includes(key) || optional.includes(key));

async function readPlan(dir) {
  const refuse = (why) => { throw new Error(`plan.json: ${why}`); };
  let bytes, raw;
  try { bytes = await readBytes(path.join(dir, "plan.json")); raw = JSON.parse(bytes.toString("utf8")); }
  catch (error) { refuse(`cannot read it (${error.code || "no valid JSON"}).`); }
  if (!shaped(raw, ["actionId", "title", "brief", "builders"], ["jobTimeoutSeconds"])) {
    refuse("expected actionId, title, brief, builders and optional jobTimeoutSeconds.");
  }
  const builders = Array.isArray(raw.builders) ? raw.builders : [];
  const names = new Set();
  for (const entry of builders) {
    if (!shaped(entry, ["name", "designs"]) || typeof entry.name !== "string" || !BUILDER.test(entry.name)
        || !Number.isInteger(entry.designs) || entry.designs < 1) refuse("each builder needs a name (letters, digits, dots, underscores, hyphens) and a number of designs.");
    // Two names that differ in case are one folder on some computers.
    const key = entry.name.toLowerCase();
    if (key === COORDINATOR || names.has(key)) refuse("each builder needs its own name, and coordinator is reserved.");
    names.add(key);
  }
  const total = builders.reduce((sum, entry) => sum + entry.designs, 0);
  if (!total || total > LIMITS.items[1]) refuse(`plan 1 to ${LIMITS.items[1]} designs in total.`);
  const timeout = raw.jobTimeoutSeconds ?? JOB_TIMEOUT_S;
  if (!Number.isFinite(timeout) || timeout <= 0) refuse("jobTimeoutSeconds must be greater than zero.");
  const jobs = [];
  for (let n = 1; jobs.length < total; n += 1) {
    for (const { name, designs } of builders) if (designs >= n) jobs.push({ itemId: `design-${jobs.length + 1}`, builder: name, n });
  }
  const plan = { sha: hash(bytes), actionId: raw.actionId, title: raw.title, brief: raw.brief, builders: builders.map((b) => b.name), jobs, timeoutMs: timeout * 1000 };
  // A fault of the header must not count as a fault of the first design. It also keeps the append action IDs in their limit.
  try {
    normalizeCreate(createBody(plan, jobs[0], PROBE));
    if (plan.actionId.length > 100) refuse("actionId must be at most 100 characters.");
  } catch (error) { if (error.name !== "StoreError") throw error; refuse(error.message); }
  return plan;
}

const itemOf = (job, content) => ({
  itemId: job.itemId, kind: "component", title: `Design ${job.itemId.slice(7)}`, preview: { format: "html", content },
});

function createBody(plan, job, content) {
  return {
    actionId: plan.actionId, workflow: "splice", title: plan.title, brief: plan.brief,
    relay: { jobs: plan.jobs.map(({ itemId, builder }) => ({ itemId, builder })) },
    items: [itemOf(job, content)],
  };
}

/**
 * Write a file in one step: no reader sees a part of it, and it survives a loss of power. With `fresh`, an existing
 * file stays and the call fails with EEXIST.
 */
async function atomic(file, value, { fresh = false } = {}) {
  const dir = path.dirname(file);
  await inspect(dir, true);
  const temporary = path.join(dir, `.${randomUUID()}.tmp`);
  let left = true;
  try {
    const handle = await fs.open(temporary, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
    try { await handle.writeFile(`${JSON.stringify(value, null, 2)}\n`); await handle.sync(); } finally { await handle.close(); }
    if (fresh) await fs.link(temporary, file);
    else { await fs.rename(temporary, file); left = false; }
  } finally { if (left) await fs.unlink(temporary).catch(() => {}); }
  await syncDir(dir);
}

/** The JSON value of a file, or undefined when there is no file. */
async function readJson(file) {
  try { return JSON.parse((await readBytes(file)).toString("utf8")); }
  catch (error) { if (error.code === "ENOENT") return undefined; throw new Error(`Cannot read ${file} (${error.code || "no valid JSON"}).`); }
}

/**
 * The message of one number, under the name `file` or its confirmed name, also when the builder confirms it during the read.
 * Null for a file that is not a message, and undefined when the number has no file.
 */
async function readMessage(box, file) {
  let changed;
  for (const name of [file, file.replace(".json", ".read.json")]) {
    try { return JSON.parse((await readBytes(path.join(box, name))).toString("utf8")); }
    catch (error) {
      if (error.name === "SyntaxError" || error.code === "UNSAFE_PATH") return null;
      if (error.code === "FILE_CHANGED") changed = error;
      else if (error.code !== "ENOENT") throw error;
    }
  }
  if (changed) throw changed; // Not a proof that the number is free.
  return undefined;
}

/** The saved state of a queue, or a new one for a queue that has no earlier work. It refuses each other content. */
async function readState(dir, plan) {
  const file = path.join(dir, "state", "state.json");
  const refuse = (why) => { throw new Error(`${file} ${why} Nothing was changed. Restore the file, or use a new queue folder with a new actionId.`); };
  const state = await readJson(file);
  if (state === undefined) {
    // The first start saves the state before a request or a message, so an earlier one proves that the file is lost.
    for (const [part, name] of [["state/posts", /\.json$/], ...[COORDINATOR, ...plan.builders].map((box) => [`out/${box}`, DELIVERY])]) {
      if ((await fs.readdir(path.join(dir, part))).some((entry) => name.test(entry))) refuse(`is missing, but ${part} holds earlier work.`);
    }
    return { version: 1, plan: plan.sha, sessionId: null, url: null, cursor: 0, pending: null, jobs: {}, deliveries: {}, silent: {} };
  }
  if (state?.version === 1 && typeof state.plan === "string" && state.plan !== plan.sha) {
    throw new Error("plan.json changed after the first start. Use a new queue folder and a new actionId for a new plan.");
  }
  const count = (value) => Number.isSafeInteger(value) && value >= 0;
  const record = (value, test) => shaped(value, [], Object.keys(value ?? {})) && Object.entries(value).every(([key, entry]) => test(entry, key));
  const planned = (itemId) => plan.jobs.some((job) => job.itemId === itemId);
  const session = (value) => { try { return sessionName(value) !== null; } catch { return false; } };
  if (!shaped(state, ["version", "plan", "sessionId", "url", "cursor", "pending", "jobs", "deliveries", "silent"]) || state.version !== 1 || state.plan !== plan.sha
      || !(state.sessionId === null ? state.url === null && state.cursor === 0 : session(state.sessionId) && typeof state.url === "string") || !count(state.cursor)
      || !record(state.jobs, (job, itemId) => planned(itemId) && shaped(job, ["round", "failed"]) && count(job.round) && (state.sessionId !== null || job.round === 0)
        && (job.failed === null || shaped(job.failed, ["round", "key", "reason"]) && count(job.failed.round) && typeof job.failed.key === "string" && typeof job.failed.reason === "string"))
      || !record(state.deliveries, (sentTo) => shaped(sentTo, ["box", "file"]) && [COORDINATOR, ...plan.builders].includes(sentTo.box) && /^\d{4,}\.json$/.test(sentTo.file))
      || !record(state.silent, (value, builder) => plan.builders.includes(builder) && Number.isFinite(value))
      || !(state.pending === null || shaped(state.pending, ["command", "file", "itemId", "round", "key"]) && planned(state.pending.itemId) && count(state.pending.round)
        && (state.sessionId === null ? state.pending.command === "create" : ["append", "round"].includes(state.pending.command))
        && typeof state.pending.key === "string" && /^design-\d+-r\d+-[0-9a-f]{12}\.json$/.test(state.pending.file))) refuse("is damaged.");
  if (state.pending && !await readJson(path.join(dir, "state", "posts", state.pending.file))) refuse(`names the saved request ${state.pending.file}, which is missing or damaged.`);
  return state;
}

/** One design file: its text and a key of this version, or the reason of a refusal. Null when it changes during the read. */
async function readDesign(file) {
  let key = "file";
  try {
    const stat = await fs.lstat(file);
    key = `file-${stat.ino}-${stat.size}-${stat.mtimeMs}-${stat.ctimeMs}`; // A change of the mode changes only the last time.
    if (!stat.isFile()) return { key, reason: "The design must be a regular file." };
    if (stat.size > LIMITS.content) return { key, reason: "The design is larger than 1 MiB." };
    const bytes = await readBytes(file);
    try {
      const content = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      return { key: hash(content), content };
    }
    catch { return { key, reason: "The design is not UTF-8 text." }; }
  } catch (error) {
    if (["ENOENT", "FILE_CHANGED"].includes(error.code)) return null;
    if (["EACCES", "EPERM"].includes(error.code)) return { key, reason: "The relay has no permission to read the design." };
    if (error.code !== "UNSAFE_PATH") throw error;
    return { key, reason: "The design must be a regular file with one hard link." };
  }
}

/** The start of a process: with its number, it names one process for good. Null when the process ended. */
async function startOf(pid) {
  if (process.platform === "linux") {
    let stat;
    try { stat = await fs.readFile(`/proc/${pid}/stat`, "utf8"); }
    catch (error) { if (["ENOENT", "ESRCH"].includes(error.code)) return null; throw error; }
    const fields = stat.slice(stat.lastIndexOf(")") + 2).split(" ");
    return "ZX".includes(fields[0]) ? null : fields[19];
  }
  try { return execFileSync("ps", ["-p", String(pid), "-o", "lstart="], { encoding: "utf8", env: { ...process.env, LC_ALL: "C", TZ: "UTC" } }).trim() || null; }
  catch (error) { if (error.status === 1) return null; throw error; }
}

/**
 * One program per queue. The lock is the file with the highest number: { pid, start, boot, space }, or { ended: true }.
 * A new program adds the next number, which only one program can do, and no program removes a lock. So a takeover never
 * touches the lock of another program. A lock that proves no end is a live one.
 */
async function lock(dir) {
  const linux = process.platform === "linux";
  const mine = {
    pid: process.pid, start: await startOf(process.pid),
    boot: linux ? (await fs.readFile("/proc/sys/kernel/random/boot_id", "utf8")).trim() : "",
    space: linux ? await fs.readlink("/proc/self/ns/pid") : "", // A container has its own process numbers.
  };
  for (;;) {
    const last = Math.max(0, ...(await fs.readdir(path.join(dir, "state"))).map((name) => Number(name.match(LOCK)?.[1] ?? 0)));
    const file = path.join(dir, "state", `lock-${last}.json`);
    if (last) {
      let holder;
      try {
        const handle = await fs.open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
        try { if ((await handle.stat()).isFile()) holder = JSON.parse(await handle.readFile("utf8")); } finally { await handle.close(); }
      } catch {}
      if (holder?.ended !== true) {
        const unknown = (why) => { throw new Error(`Another relay can run this queue: ${why}. If none runs, delete ${file}.`); };
        // The boot and the space are empty on macOS and never on Linux.
        if (!shaped(holder, Object.keys(mine)) || !Number.isSafeInteger(holder.pid) || holder.pid < 1
            || !["start", "boot", "space"].every((key) => typeof holder[key] === "string" && !holder[key] === !mine[key])) unknown("its lock is not readable");
        if (holder.boot === mine.boot) {
          if (holder.space !== mine.space) unknown("its lock comes from another container");
          if (await startOf(holder.pid) === holder.start) throw new Error(`Another relay (process ${holder.pid}) runs this queue.`);
        }
      }
    }
    const next = path.join(dir, "state", `lock-${last + 1}.json`);
    try { await atomic(next, mine, { fresh: true }); } catch (error) { if (error.code === "EEXIST") continue; throw error; }
    return () => atomic(next, { ended: true });
  }
}

/**
 * Run one queue until the review ends. `call(command, ...words)` runs one walkr-feedback command and returns its JSON,
 * or throws an error with the `code` of the server when the server answered. `emit` gets one plain object per event.
 */
export async function runRelay(dir, { call, emit, signal, waitSeconds = 2, sleep = (ms) => pause(ms, undefined, { signal }).catch(() => {}) }) {
  const plan = await readPlan(dir);
  const { builders, jobs } = plan;
  const at = (...parts) => path.join(dir, ...parts);
  for (const part of ["in", "out", "state", "state/posts", `out/${COORDINATOR}`, ...builders.flatMap((name) => [`in/${name}`, `out/${name}`])]) {
    try { await fs.mkdir(at(part), { mode: 0o700 }); } catch (error) { if (error.code !== "EEXIST") throw error; }
    await inspect(at(part), true);
  }
  const unlock = await lock(dir);
  try { return await run(); } finally { await unlock(); }

  async function run() {
    const state = await readState(dir, plan);
    const save = () => atomic(at("state", "state.json"), state);
    // What the state holds of a job: its last posted round (0: none) and its last failure { round, key, reason }.
    const of = (job) => state.jobs[job.itemId] ??= { round: 0, failed: null };
    const jobOf = (itemId) => jobs.find((job) => job.itemId === itemId);
    const hidden = (text) => builders.reduce((out, name) => out.replaceAll(new RegExp(name.replaceAll(".", "\\."), "gi"), "…"), text).slice(0, LIMITS.reason);
    let view = null, seen = 0, files = {}, tier = { n: 0, since: 0 }, sent = "", sentAt = 0, warned = false, told = null;
    const ignored = new Set(), since = new Map();
    let last = false; // The last collection: one try, also after a signal.
    await save();

    // A delivery file holds its own keys. So a stop between the file and the state writes no second copy.
    const boxes = {};
    for (const box of [COORDINATOR, ...builders]) {
      boxes[box] = 0;
      const known = new Set(Object.values(state.deliveries).filter((sentTo) => sentTo.box === box).map((sentTo) => sentTo.file));
      // A temporary file of a lost program can still be a second link of a message.
      for (const name of (await fs.readdir(at("out", box))).filter((entry) => TEMPORARY.test(entry))) await fs.unlink(at("out", box, name));
      for (const name of await fs.readdir(at("out", box))) {
        const number = name.match(DELIVERY)?.[1];
        if (!number) continue;
        boxes[box] = Math.max(boxes[box], Number(number));
        const file = `${number}.json`;
        if (!known.has(file)) register(await readMessage(at("out", box), file), { box, file });
      }
      for (const file of known) boxes[box] = Math.max(boxes[box], Number.parseInt(file, 10));
    }

    function register(message, sentTo) {
      if (Array.isArray(message?.keys)) for (const key of message.keys) if (typeof key === "string") state.deliveries[key] ??= sentTo;
    }
    const keyOf = (builder, id) => `${builder ?? COORDINATOR}|${id}`;
    const isRead = ({ box, file }) => files[box]?.read.has(file);

    /**
     * Give one message to each builder of `to`; null is the coordinator. The coordinator also stands in for the builders
     * that read no more: it gets one copy, and `late` names them.
     */
    async function deliver(to, id, message) {
      const groups = new Map();
      for (const builder of to.filter((entry) => !state.deliveries[keyOf(entry, id)])) {
        const box = builder && !files[builder]?.done ? builder : COORDINATOR;
        groups.set(box, [...groups.get(box) ?? [], builder]);
      }
      for (const [box, group] of groups) {
        const reader = box === COORDINATOR ? null : box;
        const keys = [...new Set([keyOf(reader, id), ...group.map((builder) => keyOf(builder, id))])];
        const late = reader ? [] : group.filter(Boolean);
        let sentTo = state.deliveries[keyOf(reader, id)];
        for (const content = { keys, ...(late.length ? { late } : {}), ...message(reader) }; !sentTo;) {
          const file = `${String(boxes[box] + 1).padStart(4, "0")}.json`;
          // The number can be in use: by this message, when an earlier try failed after the link, or by another file.
          let used = await readMessage(at("out", box), file);
          if (used === undefined) {
            try { await atomic(at("out", box, file), used = content, { fresh: true }); }
            catch (error) { if (error.code === "EEXIST") continue; throw error; }
          }
          boxes[box] += 1;
          if (!used?.keys?.includes(keys[0])) continue;
          sentTo = { box, file };
          emit({ event: "delivery", for: box, kind: content.kind, file: at("out", box, file) });
        }
        register({ keys }, sentTo);
      }
    }

    async function scan() {
      for (const builder of builders) {
        const designs = new Map();
        let newest = 0;
        const names = await fs.readdir(at("in", builder));
        for (const name of names) {
          const match = name.match(DESIGN);
          if (!match) continue;
          if (jobs.some((job) => job.builder === builder && job.n === Number(match[1]))) {
            designs.set(`${match[1]}/${match[2] ?? 1}`, at("in", builder, name));
            newest = Math.max(newest, (await fs.lstat(at("in", builder, name)).catch(() => null))?.ctimeMs ?? 0);
          } else if (!ignored.has(`${builder}/${name}`)) { ignored.add(`${builder}/${name}`); emit({ event: "ignored", file: at("in", builder, name), reason: "The plan has no design of this number." }); }
        }
        const read = new Set((await fs.readdir(at("out", builder))).filter((name) => name.endsWith(".read.json")).map((name) => name.replace(".read.json", ".json")));
        files[builder] = { designs, read, newest, done: names.includes("done") };
      }
      // A builder that reads no more leaves its unread files to the coordinator, unless the coordinator has the message.
      const left = new Map();
      for (const [key, sentTo] of Object.entries(state.deliveries)) {
        const id = key.slice(key.indexOf("|") + 1);
        if (!files[sentTo.box]?.done || isRead(sentTo) || state.deliveries[keyOf(null, id)]) continue;
        left.set(id, [...left.get(id) ?? [], sentTo]);
      }
      for (const [id, copies] of left) {
        // The file is the only record of a failure that a later try replaced.
        const content = messages().find((entry) => entry.id === id)?.message(null) ?? await readMessage(at("out", copies[0].box), copies[0].file);
        if (!content) continue;
        const { keys, ...message } = content;
        await deliver([null], id, () => ({ ...message, late: copies.map((entry) => entry.box) }));
      }
    }

    const fileOf = (job, round) => files[job.builder].designs.get(`${job.n}/${round}`);
    const ended = () => Boolean(view?.relay.ended);
    // The last round in the session, also when the answer to its post was lost.
    const postedOf = (job) => state.pending?.itemId === job.itemId && holds(state.pending) ? state.pending.round : of(job).round;
    const asksRound = (job) => {
      const item = view?.items.find((entry) => entry.itemId === job.itemId);
      const round = postedOf(job);
      // The builder must have the request first. A round clears the answer in the session, so an earlier post would lose it.
      return round > 0 && item?.response?.decision === "another-round" && (item.rounds?.length ?? 0) + 1 === round
        && Boolean(state.deliveries[keyOf(job.builder, `answer|${job.itemId}|${round}`)]);
    };
    const isOpen = (job) => postedOf(job) === 0 && !of(job).failed && !ended();

    async function failJob(job, round, key, reason) {
      of(job).failed = { round, key, reason: hidden(reason) };
      await send();
      await save();
      emit({ event: "failed", builder: job.builder, design: job.n, itemId: job.itemId, round, reason: of(job).failed.reason });
    }

    /** The next design to post: first designs, then second designs, then thirds; after them the requested rounds. */
    async function next() {
      const missing = (list) => list.filter((job) => !fileOf(job, of(job).round + 1));
      const late = `No design arrived in ${plan.timeoutMs / 1000} seconds.`;
      for (const job of missing(jobs.filter(isOpen)).filter((entry) => files[entry.builder].done)) {
        await failJob(job, 1, "done", "The builder ended before this design.");
      }
      const waiting = missing(jobs.filter(isOpen));
      const n = waiting[0]?.n ?? Infinity;
      if (tier.n !== n) tier = { n, since: Date.now() };
      // A builder that let one time pass gets no other one before it delivers a file.
      const over = Date.now() - tier.since >= plan.timeoutMs;
      for (const job of waiting.filter((entry) => entry.n === n)) {
        const { newest } = files[job.builder];
        if (!over && state.silent[job.builder] !== newest) continue;
        const reason = over ? late : "No design arrived, and the builder was too late for an earlier one.";
        state.silent[job.builder] = newest;
        await failJob(job, 1, "timeout", reason);
      }
      // A requested round has its own clock. It holds no other design back.
      const asked = jobs.filter(asksRound);
      for (const job of missing(asked)) {
        const round = of(job).round + 1, id = `${job.itemId}/${round}`;
        if (of(job).failed?.round === round) continue;
        if (!since.has(id)) since.set(id, Date.now());
        if (files[job.builder].done) await failJob(job, round, "done", "The builder ended before this round.");
        else if (Date.now() - since.get(id) >= plan.timeoutMs) await failJob(job, round, "timeout", late);
      }
      const firsts = ended() ? [] : jobs.filter((job) => of(job).round === 0 && job.n <= n).map((job) => ({ job, round: 1 }));
      for (const { job, round } of [...firsts, ...asked.map((job) => ({ job, round: of(job).round + 1 }))]) {
        const file = fileOf(job, round);
        if (!file) continue;
        const design = await readDesign(file);
        if (!design) return null; // It changes now. A later design must not pass it.
        if (of(job).failed?.round === round && of(job).failed.key === design.key) continue;
        if (design.reason) await failJob(job, round, design.key, design.reason);
        else return { job, round, ...design };
      }
      return null;
    }

    /** Run one command until the server gives a clear answer. An error with a code that proves a refusal passes through. */
    async function ask(command, ...words) {
      for (let attempt = 0; ; attempt += 1) {
        if (signal?.aborted && !last) throw new Stop("signal");
        try { return await call(command, ...words); }
        catch (error) {
          if (error.code && !UNCERTAIN.test(error.code)) {
            if (error.code === "NOT_FOUND") throw new Stop("deleted", "The owner deleted the session.");
            throw error;
          }
          if (last || attempt >= RETRY_MS.length) throw new Stop("unavailable", error.message);
          if (!attempt) emit({ event: "retry", command, reason: error.message.slice(0, LIMITS.reason) });
          await sleep(RETRY_MS[attempt]);
        }
      }
    }

    // The address changes when the Walkr server starts again. An older host gives none.
    async function look() {
      view = await ask("view", state.sessionId);
      seen = view.revision;
      if (view.url) state.url = view.url;
      if (told !== state.url) emit({ event: "session", sessionId: state.sessionId, url: state.url });
      told = state.url;
    }
    // The session, and not a lost answer, proves that a design arrived: its item has this round and this content.
    const holds = ({ itemId, round, key }) => {
      const item = view?.items.find((entry) => entry.itemId === itemId);
      return Boolean(item) && (item.rounds?.length ?? 0) + 1 === round && item.preview.contentSha256 === key;
    };

    async function post({ job, round, key, content }) {
      const command = !state.sessionId ? "create" : round > 1 ? "round" : "append";
      const actionId = `${plan.actionId}-${job.itemId}-r${round}-${key.slice(0, 12)}`;
      let body = { actionId, items: [command === "round" ? { itemId: job.itemId, preview: { format: "html", content } } : itemOf(job, content)] };
      if (command === "create") {
        body = createBody(plan, job, content);
        const { body: origin } = fillCreateOrigin({});
        for (const [field, value] of Object.entries(origin)) if (hidden(JSON.stringify(value)) === JSON.stringify(value)) body[field] = value;
      }
      const file = `${job.itemId}-r${round}-${key.slice(0, 12)}.json`;
      await atomic(at("state", "posts", file), body);
      state.pending = { command, file, itemId: job.itemId, round, key };
      await save();
      await settle();
    }

    /** Send the saved request of `pending`. A new start sends the same bytes again, so the server finds its action ID. */
    async function settle() {
      const { command, file, itemId, round, key } = state.pending;
      const job = jobOf(itemId);
      let answer;
      try { answer = await ask(command, ...(command === "create" ? [] : [state.sessionId]), at("state", "posts", file)); }
      catch (error) {
        if (error instanceof Stop) throw error;
        if (state.sessionId) await look();
        const item = view?.items.find((entry) => entry.itemId === itemId);
        if (holds(state.pending)) answer = { replay: true };
        else if (error.code === "INVALID_TRANSITION") {
          if (view?.outcome) throw new Stop("closed", "The review has an outcome.");
          const stale = command === "round" ? item?.response?.decision !== "another-round" : ended();
          if (!stale) throw new Stop("archived", error.message);
          state.pending = null;
          return save();
        } else if (["INVALID_REQUEST", "INVALID_ID"].includes(error.code)) {
          if (command === "append" && view.items.length >= LIMITS.items[1]) throw new Stop("full", error.message);
          state.pending = null;
          return failJob(job, round, key, error.message.replace(/^Feedback [A-Z_]+\. /, ""));
        } else throw new Stop("refused", error.message);
      }
      if (command === "create") {
        Object.assign(state, { sessionId: answer.sessionId, url: answer.url });
        told = answer.url;
        emit({ event: "session", sessionId: answer.sessionId, url: answer.url });
      }
      Object.assign(of(job), { round, failed: null });
      state.pending = null;
      await save();
      emit({ event: "posted", builder: job.builder, design: job.n, itemId, round, ...(answer.replay ? { replay: true } : {}) });
    }

    // The proof that a message names. The builder of another design gets its content too: it cannot see that design.
    function proofFor(ref, builder) {
      const job = jobOf(ref.itemId), item = view.items.find((entry) => entry.itemId === ref.itemId);
      const source = item.preview.contentSha256 === ref.contentSha256 ? item : item.rounds?.find((entry) => entry.preview?.contentSha256 === ref.contentSha256);
      return {
        itemId: ref.itemId, round: ref.round, ...(builder ? {} : { builder: job.builder }),
        ...(job.builder === builder || !builder ? { design: job.n } : {}), ...(job.builder === builder ? {} : { html: source?.preview.content ?? null }),
      };
    }

    /**
     * All messages that the state and the session hold, each with the builders that it concerns. Null is the coordinator.
     * First the last failure of each job, then all that the owner saved, oldest first, each with an `actionId`.
     */
    function messages() {
      const failures = jobs.filter((job) => of(job).failed).map((job) => {
        const { round, key, reason } = of(job).failed;
        return { itemId: job.itemId, id: `failed|${job.itemId}|${round}|${key}`, to: [job.builder], message: () => ({ kind: "failed", design: job.n, round, reason }) };
      });
      if (!view) return failures;
      const { requests, choice, ended: end } = view.relay;
      const list = requests.map((request) => ({
        actionId: request.actionId, at: request.at, id: `request|${request.actionId}`,
        to: request.target === "all" ? builders : [jobOf(request.proof.itemId).builder],
        message: (builder) => ({
          kind: "request", at: request.at, target: request.target, proof: proofFor(request.proof, builder),
          ...(request.reference ? { reference: proofFor(request.reference, builder) } : {}),
          ...(request.comment ? { comment: request.comment } : {}), marks: request.pickr,
        }),
      }));
      if (choice) {
        const { builder, n } = jobOf(choice.proof.itemId);
        list.push({ actionId: choice.actionId, at: choice.at, id: "pick", to: [builder, null], message: () => ({ kind: "pick", at: choice.at, picked: { builder, design: n, ...choice.proof } }) });
      }
      if (end) {
        const missing = end.missing.map(jobOf);
        list.push({
          actionId: end.actionId, at: end.at, id: "end", to: [...new Set(missing.map((job) => job.builder)), null],
          message: (builder) => ({ kind: "end", at: end.at, cancelled: missing.filter((job) => !builder || job.builder === builder).map((job) => ({ builder: job.builder, design: job.n })) }),
        });
      }
      for (const item of view.items) {
        const { builder, n } = jobOf(item.itemId);
        for (const { round, response } of [...(item.rounds ?? []), { round: (item.rounds?.length ?? 0) + 1, response: item.response }]) {
          if (!response) continue;
          list.push({ actionId: response.actionId, at: response.submittedAt, id: `answer|${item.itemId}|${round}`, to: [builder], message: () => ({
            kind: "answer", design: n, itemId: item.itemId, round, decision: response.decision,
            ...(response.comment ? { comment: response.comment } : {}), marks: response.pickr ?? [],
          }) });
        }
      }
      return [...failures, ...list.sort((a, b) => a.at.localeCompare(b.at))];
    }

    async function send() { for (const { id, to, message } of messages()) await deliver(to, id, message); }

    /** Read the owner's feedback once and save it. `seconds` is the longest wait for a new answer. */
    async function collect(seconds) {
      const reply = await ask("wait", state.sessionId, "--timeout", String(seconds), "--after-revision", String(state.cursor));
      if (reply.revision !== seen || reply.status === "ready") await look();
      await send();
      // Only now, and only from this reply: a later revision, such as that of an append, can hide an answer that no one read.
      if (reply.status === "ready") state.cursor = reply.revision;
      await save();
    }

    /** What is left of a job: { round, state, reason? }, or null when no design is awaited. */
    function stateOf(job) {
      const posted = postedOf(job), round = posted + 1, { failed } = of(job);
      if (posted ? !asksRound(job) : ended()) return null;
      if (failed?.round === round) return { round, state: "failed", reason: failed.reason };
      if (posted) return { round, state: fileOf(job, round) ? "queued" : "building" };
      const first = jobs.find((entry) => entry.builder === job.builder && isOpen(entry) && !fileOf(entry, 1));
      return { round, state: first === job ? "building" : "queued" };
    }

    /** Give the renderer state to the page: on a change, and at each heartbeat. */
    async function progress(running) {
      const owners = messages().filter((entry) => entry.actionId).map(({ actionId, id, to }) => [actionId, to.filter(Boolean).map((builder) => state.deliveries[keyOf(builder, id)])]);
      const all = (test) => [...new Set(owners.map(([id]) => id))].filter((id) => owners.every(([entry, sentTo]) => entry !== id || sentTo.every(test)));
      const body = {
        state: running ? "running" : "stopped",
        jobs: jobs.flatMap((job) => { const now = stateOf(job); return now ? [{ itemId: job.itemId, ...now }] : []; }),
        received: all(Boolean), read: all((sentTo) => sentTo && sentTo.box !== COORDINATOR && isRead(sentTo)),
      };
      const text = JSON.stringify(body);
      if (text === sent && Date.now() - sentAt < HEARTBEAT_MS) return;
      const file = at("state", "progress.json");
      await atomic(file, body);
      try { await call("progress", state.sessionId, file); }
      catch (error) {
        if (error.code === "NOT_FOUND") throw new Stop("deleted", "The owner deleted the session.");
        if (error.code === "INVALID_TRANSITION" && running) {
          await look();
          throw view.outcome ? new Stop("closed", "The review has an outcome.") : new Stop("archived", error.message);
        }
        // The page then shows a stale state. The designs and the feedback do not depend on it.
        if (!warned) emit({ event: "warning", reason: `The page did not get the renderer state: ${error.message.slice(0, LIMITS.reason)}` });
        warned = true;
      }
      sent = text;
      sentAt = Date.now();
    }

    let stop;
    emit({ event: "started", queue: dir, ...(state.sessionId ? { sessionId: state.sessionId } : {}) });
    try {
      if (state.sessionId) await look();
      await scan();
      await send(); // A failure that an earlier run could not write.
      for (;;) {
        if (signal?.aborted) throw new Stop("signal");
        let posted = Boolean(state.pending);
        if (posted) await settle();
        else {
          const design = await next();
          if (design) { posted = true; await post(design); }
        }
        await scan();
        if (state.sessionId) {
          await collect(posted ? 0.1 : waitSeconds);
          if (view.outcome) throw new Stop("closed", "The review has an outcome.");
          await progress(true);
          if (view.relay.choice && !posted && !jobs.some(isOpen)) throw new Stop("picked", "The owner picked a design.");
        } else if (!posted) {
          if (jobs.every((job) => of(job).failed) && builders.every((name) => files[name].done)) throw new Stop("empty", "No design was valid.");
          await sleep(500);
        }
      }
    } catch (error) {
      stop = error instanceof Stop ? error : new Stop("error", error.message);
    }
    // What the owner saved must not wait for a start that never comes: read the session one more time.
    const step = async (work) => {
      try { await work(); return true; }
      catch (error) { emit({ event: "warning", reason: `The last step failed: ${error.message.slice(0, LIMITS.reason)}` }); return false; }
    };
    const reachable = state.sessionId && !["deleted", "unavailable"].includes(stop.reason);
    last = true;
    const read = await step(reachable ? () => collect(0.1) : send);
    // After the last message, so that a builder that ended meanwhile leaves it to the coordinator.
    const scanned = await step(scan);
    if (reachable && read && !["archived", "closed"].includes(stop.reason)) await step(() => progress(false));
    await step(save);
    const collected = read && scanned && Boolean(reachable || !state.sessionId && !state.pending);
    // Each first design and each requested round that is not in the session.
    const unposted = jobs.flatMap((job) => {
      const posted = postedOf(job), round = posted + 1, { failed } = of(job), file = files[job.builder]?.designs.get(`${job.n}/${round}`);
      const asked = view?.items.find((item) => item.itemId === job.itemId)?.response?.decision === "another-round";
      if (posted && !asked) return [];
      const reason = failed?.round === round ? failed.reason : null;
      return [{
        builder: job.builder, design: job.n, itemId: job.itemId, round,
        state: !posted && ended() ? "cancelled" : reason ? "failed" : file ? "queued" : "building",
        ...(reason ? { reason } : {}), ...(file ? { file } : {}),
      }];
    });
    const undelivered = messages().flatMap(({ actionId, itemId, id, to }) => to.filter((builder) => !state.deliveries[keyOf(builder, id)])
      .map((builder) => ({ for: builder ?? COORDINATOR, kind: id.split("|")[0], ...(actionId ? { actionId } : { itemId }) })));
    const unread = Object.values(state.deliveries).filter((sentTo) => sentTo.box !== COORDINATOR && !isRead(sentTo)).map(({ box, file }) => at("out", box, file));
    const done = {
      event: "stopped", reason: stop.reason, ...(stop.message ? { message: stop.message.slice(0, LIMITS.reason) } : {}),
      sessionId: state.sessionId, url: state.url, unposted, unread, undelivered, collected,
    };
    emit(done);
    return done;
  }
}

/** The `call` of runRelay: one child process of walkr-feedback for each command, also in remote mode. */
export function cliCall({ here = false, env: outer = process.env } = {}) {
  // The saved create request holds the origin. A repeat must send the same bytes, so the child must find none to add.
  const env = { ...outer };
  for (const name of ["HERDR_ENV", "HC_TERMINAL_ID", "HERDR_PANE_ID"]) delete env[name];
  const run = promisify(execFile);
  return async (command, ...words) => {
    try {
      const { stdout } = await run(process.execPath, [CLI, ...(here ? ["--here"] : []), command, ...words], { cwd: "/", env, maxBuffer: 1 << 29, timeout: 90_000, killSignal: "SIGKILL" });
      return JSON.parse(stdout);
    } catch (error) {
      const answer = /^Feedback ([A-Z_]+|HTTP_\d+)\..*$/m.exec(error.stderr ?? "");
      throw Object.assign(new Error(answer?.[0] ?? (String(error.stderr ?? "").trim().split("\n").at(-1) || error.message.split("\n")[0])), { code: answer?.[1] });
    }
  };
}

/** `walkr-feedback relay <queue>`. Exit 0 only when the review ended and nothing is left. */
export async function relayCommand(dir, { here = false } = {}) {
  const abort = new AbortController();
  for (const name of ["SIGINT", "SIGTERM"]) process.once(name, () => abort.abort());
  const done = await runRelay(dir, { call: cliCall({ here }), emit: (event) => process.stdout.write(`${JSON.stringify(event)}\n`), signal: abort.signal });
  if (done.unposted.length || done.undelivered.length || !done.collected || !["picked", "closed"].includes(done.reason)) process.exitCode = 1;
}
