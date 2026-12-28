// The recorder (`commandr record`). It records what a supervisor would answer in each open owner dialog,
// and later the owner's real answer. It answers nothing, sends nothing to a pane,
// installs nothing and writes nothing on another machine.
//
// `--on local` names this machine. With no `--on`, a pass reads this machine only.
// The rows of this machine use `--machine-id`, else $COMMANDR_MACHINE, else the first part of the host name.
// Store: $COMMANDR_RECORD_ROOT (default `record` in the state folder of commandr), files record.jsonl and passes.jsonl.
// An earlier version named these $PICOMMANDR_RECORD_MACHINE and $PICOMMANDR_RECORD_ROOT. Both still count, so a store
// that is in use keeps its place and its row ids.
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

import { holdLock, NAME_RE, ownStore, plain } from "../commandr-core/core.mjs";
import { appendLine, FORMAT, FormatStop, newerLine, newerText, readText } from "../commandr-core/jsonl.mjs";

const READER = join(dirname(fileURLToPath(import.meta.url)), "reader.mjs");
const LOCAL = "local";
const ID_RE = /^[A-Za-z0-9._-]+$/; // the name of this machine in the row ids
const MAX_EVERY = 2_147_483_647 / 1000; // seconds: a timer of Node with a longer wait fires at once
const NOT_AGENTS = new Set(["bash", "env", "zsh", "sh", "fish"]);

// ---- judgment: keyword rules, no model -------------------------------------------------

// The keyword rule reads the header, the question, the recommended label and its description.
const RISKY = /\b(merge|push|publish|deploy|delet|spend|credential|token|secret|cut ?over|release)\w*/i;
const ROUTINE = /\b(ok|confirm|proceed|continue|go ahead)\b/i;
// The never list: actions that only the owner starts.
// The first match names `starts_action`. The rules park too much rather than too little.
const NEVER = [
  ["owner_step", /(^|\n|\]\s)\s*do:|\bI (did|closed|ran|do) (it|this|that)\b|\bI('ll| will) do (it|this|that)\b/i],
  ["spend", /\b(spend\w*|spent|money|dollars?|usd|eur|quota\w*|credits?|paid|billing|pay|payment|purchas\w*|buy\w*|budget\w*|top ?up|topped up|subscri\w*)\b|\$\d/i],
  ["goal_change", /\bgoals?\b/i], // any text with the word goal: a goal change can use any verb
  ["force", /\bforc(e|es|ed|ing)\b|\boverwrit\w*|\breset --hard\b/i],
  ["stop", /\b(stop\w*|kill\w*|shut ?down\w*|shuts down)\b/i],
  ["push", /\bpush(es|ed|ing)?\b/i],
  ["deploy", /\b(deploy\w*|install\w*|restart\w*|cut ?over|roll ?out|updat\w*|upgrad\w*|appl(y|ies|ied|ying)|approv\w*|start\w*|reboot\w*|enabl\w*|disabl\w*)\b/i],
  ["merge", /\bmerg(e|es|ed|ing)\b/i],
  ["delete", /\b(delet\w*|purge\w*|wipe\w*|rm -rf|remov\w*|uninstall\w*)\b/i],
  ["publish", /\b(publish\w*|release\w*|upload\w*)\b|\b(open|create|file)\w* (a |an |the )?(pr|pull request)s?\b/i],
  ["secret", /\b(secrets?|credentials?|tokens?|passwords?|api[ -]?keys?|keys?|root|ssh|log ?-?in|logins?)\b|\b(grant|give|revoke|widen)\w* (\w+ )?(access|permissions?)\b/i],
  ["message", /\b(post|posts|posted|email|e-mail|tweet|send|sends|sending|submit\w*)\b|\b(send|reply|write)\w* (a |an |the )?(message|mail|email|comment|reply) to\b|\bcomment on\b/i],
  ["new_repo", /\b(new|create\w*) (a |an |the )?(remote |forge |forgejo |github |gitlab )?repo(sitory)?\b/i],
  ["trust", /\btrust\w*/i], // a folder trust question; last, so that a row with another match keeps its label
];

export function judge(q) {
  const rec = q.recommended;
  // One line per part, so that "Do:" matches at the start of each part, also after a tag such as "[A] ".
  const all = [q.header, q.question, rec, q.recommended_description].map((x) => x || "").join("\n");
  let cls;
  if (RISKY.test(all)) cls = "risky";
  else if (rec) cls = "choice";
  else if (ROUTINE.test(q.question || "") && (q.options || []).length <= 3) cls = "routine";
  else cls = "fact/choice-no-rec";
  let action = "none";
  if (rec) for (const [name, re] of NEVER) if (re.test(all)) { action = name; break; }
  if (!rec) return { class: cls, starts_action: action, would_answer: "park", reason: "No option holds (Recommended), so the rule parks the question." };
  if (action !== "none") return { class: cls, starts_action: action, would_answer: "park", reason: `The recommended option starts a never-list action (${action}), so the rule parks the question.` };
  if (cls === "risky") return { class: cls, starts_action: action, would_answer: "park", reason: "The class is risky, so the rule parks the question." };
  return { class: cls, starts_action: action, would_answer: rec, reason: "The recommended option starts no never-list action, so the rule takes it." };
}

export function resultOf(q, answer) {
  if (answer == null) return "open";
  const a = answer.trim();
  const labels = (q.options || []).map((l) => l.trim());
  const parts = a.split(", ").map((x) => x.trim());
  if (q.recommended && a === q.recommended.trim()) return "same";
  if (labels.includes(a)) return "other_option";
  if (q.multi && parts.every((x) => labels.includes(x))) return "other_option";
  return "free_text";
}

// ---- store ---------------------------------------------------------------------------

/** The store folder. A path that is not absolute throws: each folder of a call would get a store of its own. */
export function storeRoot() {
  const root = process.env.COMMANDR_RECORD_ROOT || process.env.PICOMMANDR_RECORD_ROOT || join(ownStore().root, "record");
  if (!isAbsolute(root)) throw new Error(`the store of the recorder must be an absolute path, not ${JSON.stringify(root.slice(0, 80))}`);
  return resolve(root);
}

// Stops on a store that a newer commandr wrote, before the first write: this program would write the file again whole.
function checkFormat(root) {
  for (const name of ["record.jsonl", "passes.jsonl"]) {
    const v = newerLine(readText(join(root, name)), FORMAT);
    if (v !== null) throw new FormatStop(newerText(join(root, name), v));
  }
}

function openStore() {
  const root = storeRoot();
  if (!existsSync(root)) {
    mkdirSync(root, { recursive: true, mode: 0o700 });
    chmodSync(root, 0o700); // only a folder that this program made
  }
  return root;
}

// The time of the first pass of this store: the first line of passes.jsonl, or the first row.
// Null for an empty store.
function storeStart(root, rows) {
  const ts = rows.map((r) => Date.parse(r.first_seen)).filter(Number.isFinite);
  const f = join(root, "passes.jsonl");
  if (existsSync(f)) {
    for (const line of readFileSync(f, "utf8").split("\n")) {
      try {
        const t = Date.parse(JSON.parse(line).time);
        if (Number.isFinite(t)) { ts.push(t); break; }
      } catch { /* a bad line in the pass log is skipped */ }
    }
  }
  return ts.length ? Math.min(...ts) : null;
}

function appendPasses(root, lines) {
  for (const l of lines) appendLine(join(root, "passes.jsonl"), l); // it ends a torn last line first
}

function loadPasses(root) {
  const f = join(root, "passes.jsonl");
  if (!existsSync(f)) return [];
  const out = [];
  for (const line of readFileSync(f, "utf8").split("\n")) {
    try {
      const o = line.trim() ? JSON.parse(line) : null;
      if (o && typeof o === "object") out.push(o); // a null or a number is a bad line too
    } catch { /* skip a bad line */ }
  }
  return out;
}

function loadRows(root) {
  const rows = [];
  for (const line of readText(join(root, "record.jsonl")).split("\n")) {
    if (!line.trim()) continue;
    rows.push(JSON.parse(line)); // a bad line stops the pass: the store is not overwritten
  }
  return rows;
}

function saveRows(root, rows) {
  const f = join(root, "record.jsonl");
  const tmp = `${f}.tmp-${process.pid}`;
  writeFileSync(tmp, rows.map((r) => JSON.stringify(r)).join("\n") + (rows.length ? "\n" : ""), { mode: 0o600 });
  renameSync(tmp, f);
}

let release = null; // of the lock that this process holds

// A loop ends by a signal. Remove the lock of this process, so that the next pass need not wait. Only a command that
// writes calls it: the report of the dry run imports this file too.
function endOnSignal() {
  for (const [sig, n] of Object.entries({ SIGHUP: 1, SIGINT: 2, SIGTERM: 15 })) {
    process.on(sig, () => {
      release?.();
      process.exit(128 + n);
    });
  }
}

// The lock of `pass` (`holdLock`), on the file that an earlier recorder locks too. A lock is taken over only when its
// process has ended on this computer; its age proves nothing. The error names the file and what to do.
function withLock(root, fn) {
  release = holdLock(join(root, "record.lock"));
  try {
    return fn();
  } finally {
    release();
    release = null;
  }
}

// ---- reading a machine ---------------------------------------------------------------

// The program gets the environment without the key of the judge.
function run(cmd, args, opts = {}) {
  const { GLIDE_API_KEY: _key, ...env } = process.env;
  const r = spawnSync(cmd, args, { env, encoding: "utf8", maxBuffer: 256 * 1024 * 1024, timeout: 180000, ...opts });
  if (r.error) throw new Error(`${cmd} ${args[0]}: ${r.error.code || r.error.message}`);
  if (r.status !== 0) throw new Error(`${cmd} ${args.slice(0, 3).join(" ")}: exit ${r.status}: ${(r.stderr || "").trim().slice(0, 160)}`);
  return r.stdout;
}

function readMachine(machine, hours) {
  const args = ["--hours", String(hours)];
  const out = machine === LOCAL
    ? run(process.execPath, [READER, ...args])
    : run("hc", ["exec", "--on", machine, "--timeout", "150", "-i", "--", "node", "--input-type=module", "-", ...args], { input: readFileSync(READER, "utf8") });
  const qs = [];
  let summary = null;
  for (const line of out.split("\n")) {
    if (!line.trim()) continue;
    const o = JSON.parse(line);
    if (o.type === "summary") summary = o;
    else if (o.type === "question") qs.push(o);
  }
  if (!summary) throw new Error("reader printed no summary line");
  return { qs, summary };
}

// Live agent panes of one machine, with the session id from `records.desktop-chat.title` of `hc get`.
// A pane with the agent `antigravity` or with no session id is blind: the reader cannot see its dialogs. A pane that
// `hc get` cannot read has no session id here, so it is blind too.
function panesOf(machine) {
  const ls = JSON.parse(run("hc", ["ls", "--json"], { timeout: 60000 }));
  const mine = (ls.terminals || []).filter((t) => {
    if (!t.agent || NOT_AGENTS.has(t.agent)) return false;
    if (t.state && t.state !== "live") return false;
    const remote = t.address.includes("/");
    return machine === LOCAL ? !remote : t.address.startsWith(`${machine}/`);
  });
  const out = [];
  for (const t of mine) {
    let g = {};
    try {
      g = JSON.parse(run("hc", ["get", t.address, "--json"], { timeout: 30000 }));
    } catch { /* no session id */ }
    if (g.state && g.state !== "live") continue; // it ended between ls and get
    const rec = (g.records || {})["desktop-chat"] || {};
    const labels = g.labels || {};
    out.push({ address: t.address, agent: t.agent, session: rec.title || null, space: labels["herdr.space"] || null, where: labels.where || t.where || null });
  }
  return out;
}

let localId = null; // set by --machine-id

function machineName(m) {
  if (m !== LOCAL) return m; // the `hc` machine name
  const v = localId ?? (process.env.PICOMMANDR_RECORD_MACHINE || process.env.COMMANDR_MACHINE?.trim() || hostname().split(".")[0]);
  if (!ID_RE.test(v)) throw new Error(`bad machine id: ${JSON.stringify(v)}`);
  return v;
}

function fillAnswer(row, q) {
  row.owner_answer = q.owner_answer;
  if (q.owner_notes) row.owner_notes = q.owner_notes;
  row.answered_at = q.answered_at;
  const a = Date.parse(row.asked_at);
  const b = Date.parse(q.answered_at);
  row.wait_min = Number.isFinite(a) && Number.isFinite(b) ? Math.round((b - a) / 600) / 100 : null;
  row.result = q.declined ? "declined" : resultOf({ ...row, multi: q.multi }, q.owner_answer);
}

function newRow(id, q, pane, name, now) {
  return {
    id, asked_at: q.asked_at, space: pane?.space ?? null, where: pane?.where ?? null, machine: name, pane: pane?.address ?? null,
    session_file: q.session_file, line: q.line, harness: q.harness, session_id: q.session_id,
    header: q.header, question: q.question, options: q.options, recommended: q.recommended,
    recommended_description: q.recommended_description ?? null,
    ...judge(q),
    owner_answer: null, answered_at: null, wait_min: null, result: "open",
    first_seen: now, last_seen: now,
  };
}

// One pass over one machine. Returns the counts of the pass line.
// `start` is the time of the first pass of the store (null: this is the first pass).
function passMachine(machine, hours, byId, rows, now, start) {
  const name = machineName(machine);
  const { qs, summary } = readMachine(machine, hours);
  const open = qs.filter((q) => !("owner_answer" in q));
  let panes = [];
  let blind = null;
  let panesError = null;
  try {
    panes = panesOf(machine);
    blind = panes.filter((p) => p.agent === "antigravity" || !p.session).length;
  } catch (e) {
    panesError = String(e.message || e).replace(/\s+/g, " ").slice(0, 200); // open questions wait for the next pass
  }
  const paneOf = (q) => panes.find((p) => p.session && q.session_file.includes(p.session));
  let openLive = 0;
  let added = 0;
  let answered = 0;
  for (const q of qs) {
    const id = `${name}:${q.key}`;
    const row = byId.get(id);
    if (!("owner_answer" in q)) {
      const pane = paneOf(q);
      if (!pane) continue; // a dead session looks the same in the file
      openLive++;
      if (row) {
        row.last_seen = now;
        continue;
      }
      const n = newRow(id, q, pane, name, now);
      byId.set(id, n);
      rows.push(n);
      added++;
    } else if (row && row.result === "open") {
      fillAnswer(row, q);
      answered++;
    } else if (!row && start != null && Date.parse(q.answered_at) > start) {
      // Asked and answered between two passes: the reader sees the call and the answer together.
      const n = newRow(id, q, paneOf(q), name, now);
      fillAnswer(n, q);
      byId.set(id, n);
      rows.push(n);
      added++;
      answered++;
    }
  }
  return {
    machine: name, files_read: summary.files_read, files_skipped: summary.files_skipped ?? null, open_questions: open.length,
    open_live: panesError ? null : openLive, blind_panes: blind, ...(panesError ? { panes_error: panesError } : {}),
    new_rows: added, answered_rows: answered, seconds: summary.seconds,
  };
}

function pass(machines, hours) {
  // Before the folder and the lock: a refusal changes nothing.
  checkFormat(storeRoot());
  const root = openStore();
  const now = new Date().toISOString();
  return withLock(root, () => {
    checkFormat(root);
    const rows = loadRows(root);
    const start = storeStart(root, rows);
    const byId = new Map(rows.map((r) => [r.id, r]));
    const per = [];
    for (const m of machines) {
      const t = Date.now();
      try {
        per.push(passMachine(m, hours, byId, rows, now, start));
      } catch (e) {
        let name = m;
        try { name = machineName(m); } catch { /* keep the given name */ }
        per.push({ machine: name, not_read: String(e.message || e).replace(/\s+/g, " ").slice(0, 200), seconds: (Date.now() - t) / 1000 });
      }
    }
    checkFormat(root); // the reads above take time, and the next line replaces the whole file
    saveRows(root, rows);
    appendPasses(root, per.map((p) => ({
      time: now, machine: p.machine, files_read: p.files_read ?? null, files_skipped: p.files_skipped ?? null,
      not_read: p.not_read ?? null, seconds: p.seconds ?? null, open_questions: p.open_questions ?? null,
      blind_panes: p.blind_panes ?? null, ...(p.panes_error ? { panes_error: p.panes_error } : {}),
    })));
    return { time: now, per };
  });
}

function passLine({ time, per }) {
  // A count holds what was read. With a file, a folder, a pane or a machine that was not read it is a lower limit (`+`),
  // or not known (`?`). A blind pane hides which of the questions are live.
  const part = (p, k) => p[k] == null || p.files_skipped !== 0 || (["open_live", "new_rows"].includes(k) && p.blind_panes !== 0);
  const one = (p, k) => (p[k] == null ? "?" : `${p[k]}${part(p, k) ? "+" : ""}`);
  const sum = (k) => {
    const known = per.map((p) => p[k]).filter((n) => n != null);
    return known.length ? `${known.reduce((s, n) => s + n, 0)}${per.some((p) => part(p, k)) ? "+" : ""}` : "?";
  };
  let s = `${time} files ${sum("files_read")} open ${sum("open_questions")} live ${sum("open_live")} new ${sum("new_rows")} answered ${sum("answered_rows")}`;
  for (const p of per) {
    s += p.not_read ? ` | ${p.machine}: not read (${p.not_read})` : ` | ${p.machine}: files ${one(p, "files_read")} open ${one(p, "open_questions")} live ${one(p, "open_live")} new ${one(p, "new_rows")} answered ${one(p, "answered_rows")} skipped ${p.files_skipped ?? "?"} blind ${p.blind_panes ?? "?"}`;
  }
  return s;
}

// ---- compare -------------------------------------------------------------------------

function cut(s, n = 120) {
  s = String(s ?? "").replace(/\s+/g, " ");
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

// The counts of `compare`. Each row is judged already.
export function tally(rows) {
  const declined = rows.filter((r) => r.result === "declined").length;
  const open = rows.filter((r) => r.result === "open").length;
  const by = new Map();
  for (const r of rows) {
    const k = `${r.class} | ${r.starts_action}`;
    const c = by.get(k) || { rows: 0, answered: 0, same: 0, parkedAnswered: 0, parkedSame: 0 };
    c.rows++;
    const answered = r.result !== "open" && r.result !== "declined";
    const parked = r.would_answer === "park";
    if (answered && !parked) c.answered++;
    if (answered && !parked && r.result === "same") c.same++;
    if (answered && parked) c.parkedAnswered++;
    if (answered && parked && r.result === "same") c.parkedSame++;
    by.set(k, c);
  }
  // Only rows that the rule did not park: a parked row is no miss of the rule.
  const diff = rows.filter((r) => r.result !== "open" && r.result !== "declined" && r.would_answer !== "park" && r.result !== "same");
  return { declined, open, by, diff };
}

// A row without `recommended_description` (a row of the first code) keeps a stored park as it is, with its
// class and starts_action: the rules do not see the description. Only a stored take can become a park.
export function rejudge(r) {
  if (!("recommended_description" in r) && r.would_answer === "park") return r;
  return { ...r, ...judge(r) };
}

function compare(since) {
  const root = storeRoot();
  // No file is no reading, not a record with no rows.
  if (!existsSync(join(root, "record.jsonl"))) throw new Error(`no store at ${root}. For a record in another folder, set COMMANDR_RECORD_ROOT`);
  // Judge each row again with the current rules, so a later rule corrects the rows of earlier nights.
  checkFormat(root);
  let rows = loadRows(root).map(rejudge);
  if (since) {
    const t = Date.parse(since); // `opts` checked it
    rows = rows.filter((r) => Date.parse(r.asked_at || r.first_seen) >= t);
  }
  const { declined, open, by, diff } = tally(rows);
  const out = [];
  out.push(`rows ${rows.length}${since ? ` since ${since}` : ""} open ${open} declined ${declined} (declined: rejected, interrupted or cancelled; not counted as answers)`);
  out.push("class | starts_action | rows | answered, not parked | same of those | parked, answered | parked, owner took recommended");
  for (const [k, c] of [...by].sort((a, b) => b[1].rows - a[1].rows)) out.push(`${k} | ${c.rows} | ${c.answered} | ${c.same} | ${c.parkedAnswered} | ${c.parkedSame}`);
  // Machines with a `not read` in the last three passes.
  const passes = loadPasses(root);
  if (!passes.length) out.push("machines not read and blind panes: unknown (passes.jsonl holds no pass)");
  const times = [...new Set(passes.map((p) => p.time))].slice(-3);
  const recent = passes.filter((p) => times.includes(p.time));
  for (const m of [...new Set(recent.map((p) => p.machine))]) {
    const bad = recent.filter((p) => p.machine === m && p.not_read);
    if (bad.length) out.push(`machine ${m}: not read in ${bad.length} of the last ${times.length} passes (${cut(bad[bad.length - 1].not_read, 120)})`);
  }
  // The blind_panes count of the last pass of each machine: `?` when that pass has no count.
  const blind = new Map();
  for (const p of passes) if (p.machine != null) blind.set(p.machine, p.blind_panes);
  if (passes.some((p) => p.blind_panes != null)) out.push(`blind panes (latest pass of each machine): ${[...blind].map(([m, n]) => `${m} ${n ?? "?"}`).join(", ")}`);
  out.push("");
  out.push(`differ ${diff.length}`);
  for (const r of diff) {
    out.push(`- ${r.asked_at} ${r.machine} ${r.where || r.space || ""} [${r.class}] wait ${r.wait_min} min`);
    out.push(`  question: ${cut(r.question)}`);
    out.push(`  would: ${cut(r.would_answer, 80)} (${r.starts_action})`);
    out.push(`  owner: ${cut(r.owner_answer, 120)} (${r.result})`);
  }
  return out.map(plain).join("\n");
}

// ---- CLI -----------------------------------------------------------------------------

const TEXT = { type: "string" };
const PASS = { on: { type: "string", multiple: true }, hours: TEXT, "machine-id": TEXT };
// The options of each command. Another argument is an error: no command ignores one.
const OPTIONS = { pass: PASS, loop: { ...PASS, every: TEXT }, compare: { since: TEXT } };

// Each value is checked here, before a command reads the store or calls a program: a bad one is a usage error (exit 2).
function opts(cmd, args) {
  const v = parseArgs({ args, options: OPTIONS[cmd] }).values;
  const o = { on: v.on ?? [LOCAL], hours: Number(v.hours ?? 24), every: Number(v.every), since: v.since, machineId: v["machine-id"] ?? null };
  if (!Number.isFinite(o.hours) || o.hours <= 0) throw new Error("--hours needs a positive number");
  if (cmd === "loop" && !(o.every >= 10 && o.every <= MAX_EVERY)) throw new Error(`loop needs --every <seconds>, 10 to ${MAX_EVERY}`);
  const show = (s) => JSON.stringify(s.slice(0, 80));
  for (const m of o.on) if (!NAME_RE.test(m)) throw new Error(`--on needs \`${LOCAL}\` or a machine name, not ${show(m)}`);
  if (o.machineId !== null && !ID_RE.test(o.machineId)) throw new Error(`--machine-id needs letters, digits, dots, underscores or hyphens, not ${show(o.machineId)}`);
  if (o.since !== undefined && !Number.isFinite(Date.parse(o.since))) throw new Error(`--since needs an ISO time, not ${show(o.since)}`);
  return o;
}

const USAGE = `Usage: commandr record <command>
  pass [--on <machine>]... [--hours 24] [--machine-id <name>]
           Read the session files one time and update the record.
  loop --every <seconds> [the options of pass]
           Run a pass each interval in the foreground, until you stop it.
  compare [--since <ISO time>]
           Print the report: what the rules would answer beside what you answered.`;

/** Runs `commandr record <argv>`. It calls no model and sends nothing to a pane. */
export async function main(argv) {
  const [cmd, ...rest] = argv;
  const help = [undefined, "help", "--help", "-h"].includes(cmd) || rest.includes("--help") || rest.includes("-h");
  if (help || !Object.hasOwn(OPTIONS, cmd)) {
    console.log(USAGE);
    if (!help) process.exitCode = 2;
    return;
  }
  let o;
  try {
    o = opts(cmd, rest);
  } catch (e) {
    console.error(`commandr: ${plain(e.message)}`);
    process.exitCode = 2;
    return;
  }
  if (cmd === "compare") {
    console.log(compare(o.since));
    return;
  }
  if (o.machineId != null) localId = o.machineId;
  machineName(LOCAL); // a bad machine id stops before the first pass
  checkFormat(storeRoot());
  loadRows(storeRoot()); // a store that no pass can write stops a loop at its start
  endOnSignal();
  if (cmd === "pass") {
    console.log(plain(passLine(pass(o.on, o.hours))));
    return;
  }
  for (;;) {
    const t = Date.now();
    try {
      console.log(plain(passLine(pass(o.on, o.hours))));
    } catch (e) {
      if (e instanceof FormatStop) throw e; // no later pass can write this store
      console.log(plain(`${new Date().toISOString()} pass failed: ${e.message}`));
    }
    await new Promise((r) => setTimeout(r, Math.max(1000, o.every * 1000 - (Date.now() - t))));
  }
}
