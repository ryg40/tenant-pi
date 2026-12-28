// Recorder reader. Self-contained: it imports only `node:` modules, so it can run
// from standard input on another machine (`hc exec --on <m> -i -- node --input-type=module -`).
// It reads Claude Code and Pi session files that changed in the last N hours and prints
// one JSON line per dialog question, then one summary line. It writes nothing.
//
// Usage: node reader.mjs [--hours 24]
// Session roots from the environment (path list, for tests and odd hosts):
//   COMMANDR_RECORD_CLAUDE_ROOTS  default ~/.claude/projects and ~/.local/state/claude-accounts/*/projects
//   COMMANDR_RECORD_PI_ROOTS      default ~/.pi/agent/sessions and ~/.pi/profiles/*/sessions
// Each name also counts with PICOMMANDR in place of COMMANDR, the prefix of an earlier version.
import { readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, delimiter, join } from "node:path";

const NAMES = ["AskUserQuestion", "ask_user_question"];

function argHours() {
  const i = process.argv.indexOf("--hours");
  const h = i >= 0 ? Number(process.argv[i + 1]) : 24;
  if (!Number.isFinite(h) || h <= 0) throw new Error(`bad --hours value: ${process.argv[i + 1]}`);
  return h;
}

let skipped = 0; // files and folders that cannot be read: what they hold is not known, and the next pass tries again

function entries(p) {
  try {
    return readdirSync(p, { withFileTypes: true });
  } catch (err) {
    if (err.code !== "ENOENT") skipped++; // only an absent folder holds nothing
    return [];
  }
}

const dirs = (p, list = entries(p)) => list.filter((d) => d.isDirectory()).map((d) => join(p, d.name));
const files = (p, list = entries(p)) => list.filter((d) => d.isFile() && d.name.endsWith(".jsonl")).map((d) => join(p, d.name));

function walk(p, out = []) {
  const list = entries(p); // one time, so that a folder that cannot be read counts one time
  out.push(...files(p, list));
  for (const d of dirs(p, list)) walk(d, out);
  return out;
}

function roots(name, defaults) {
  const v = process.env[name] || process.env[`PI${name}`];
  return v ? v.split(delimiter).filter(Boolean) : defaults;
}

function sessionFiles(hours) {
  const h = homedir();
  const cut = Date.now() - hours * 3600 * 1000;
  const claude = roots("COMMANDR_RECORD_CLAUDE_ROOTS", [
    join(h, ".claude/projects"),
    ...dirs(join(h, ".local/state/claude-accounts")).map((d) => join(d, "projects")),
  ]);
  const pi = roots("COMMANDR_RECORD_PI_ROOTS", [
    join(h, ".pi/agent/sessions"),
    ...dirs(join(h, ".pi/profiles")).map((d) => join(d, "sessions")),
  ]);
  const seen = new Set();
  const out = [];
  const add = (harness, f) => {
    let rp;
    try {
      rp = realpathSync(f);
      if (seen.has(rp)) return;
      seen.add(rp);
      if (statSync(rp).mtimeMs >= cut) out.push([harness, rp]);
    } catch (err) {
      if (err.code !== "ENOENT") skipped++; // else the file went away between list and stat
    }
  };
  // Claude: top level of each project folder only; subagent files are below <session>/subagents/.
  for (const r of claude) for (const d of dirs(r)) for (const f of files(d)) add("claude", f);
  for (const r of pi) for (const f of walk(r)) add("pi", f);
  return out;
}

function text(c) {
  if (typeof c === "string") return c;
  if (Array.isArray(c)) return c.map((x) => (x && typeof x.text === "string" ? x.text : "")).join(" ");
  return "";
}

function questionsOf(input) {
  let qs = (input && input.questions) || [];
  if (typeof qs === "string") {
    try {
      qs = JSON.parse(qs);
    } catch {
      qs = [];
    }
  }
  return Array.isArray(qs) ? qs : [];
}

// The answer of question i.
function answerOf(q, i, res) {
  let an = null;
  let notes = null;
  const ans = res.answers;
  if (ans && !Array.isArray(ans) && typeof ans === "object") {
    // Own keys only: the text of a question can be the name of an inherited member, for example `constructor`.
    const own = (o) => (o && typeof o === "object" && Object.hasOwn(o, q.question) ? o[q.question] ?? null : null);
    an = own(ans);
    notes = own(res.annotations);
  } else if (Array.isArray(ans)) {
    const z = ans.find((v) => v && v.questionIndex === i);
    if (z) {
      an = z.answer ?? z.selected ?? null;
      notes = z.notes ?? null;
    }
  }
  if (Array.isArray(an)) an = an.join(", ");
  if (an == null && res.text) {
    const k = `"${q.question}"="`;
    const j = res.text.indexOf(k);
    if (j >= 0) an = res.text.slice(j + k.length).split('", "')[0].split('". You can now')[0];
  }
  // A rejected, interrupted or cancelled dialog is no answer of the owner: keep only a short marker.
  if (an == null && res.declined) return { an: "(declined)", notes: null, declined: true };
  if (an == null) an = res.text ? `(no answer) ${res.text.slice(0, 200)}` : "(no answer)";
  if (notes != null && typeof notes !== "string") notes = JSON.stringify(notes);
  return { an: String(an), notes, declined: false };
}

// The calls of one file: each id holds a list of occurrences {line, ts, ids, input, res, again, unsure}, and the
// texts of all its results (`timed`, and `copied` for the results with no time). `ids` holds the message ids of its
// timed call lines. A call id can be in a file more than one time:
// - Claude Code writes a copy of a call and of its result in a later `api-request-blob` line, with no time. The copy can
//   also come before the line with the time. A call line with no time and the same input as an occurrence of its id, and
//   a timed line with the same input as an untimed occurrence, are that occurrence; it keeps the time of the timed line.
//   The same timed line two times is one occurrence too.
// - A call line with a time that no occurrence of its id has is a new occurrence: the id is used again.
// - A result goes only to an occurrence whose call stands before it. The link of a timed result (Pi `parentId`, Claude
//   `parentUuid`) decides when it names a timed call line. Else the result goes to the one occurrence of its id. With more
//   than one, nothing decides: the result goes to none, and each occurrence with no timed result has an answer that is not
//   sure (`unsure`), until a link gives it a result.
// - The first timed result of an occurrence stays, and it replaces an untimed one. The later timed ones are in `again`: a
//   question whose answer in `again` is another one has an answer that is not sure.
// - After the whole file (`settleCopies`): when an id has more than one occurrence, an untimed result is never an answer.
//   `timed` and `copied` keep each text until then, also of a result that no occurrence took.
// The message id of a line (Pi `id`, Claude `uuid`) and its link to the line before it.
const lineId = (o) => (typeof o.uuid === "string" ? o.uuid : typeof o.id === "string" ? o.id : null);
const lineLink = (o) => (typeof o.parentUuid === "string" ? o.parentUuid : typeof o.parentId === "string" ? o.parentId : null);

function addCall(calls, id, call) {
  if (!calls.has(id)) calls.set(id, { list: [], timed: new Set(), copied: new Set() });
  const { list } = calls.get(id);
  const same = JSON.stringify(call.input);
  if (!call.ts) {
    if (!list.some((o) => JSON.stringify(o.input) === same)) list.push({ ...call, ids: new Set(), again: [], unsure: false });
    return;
  }
  const known = list.find((o) => o.ts === call.ts) ?? list.find((o) => !o.ts && JSON.stringify(o.input) === same);
  if (known) {
    // Only a timed call line gives a message id: a copy has its own line id, and no result links to it.
    if (call.lineId) known.ids.add(call.lineId);
    if (!known.ts) Object.assign(known, { line: call.line, ts: call.ts });
    return;
  }
  list.push({ ...call, ids: new Set(call.lineId ? [call.lineId] : []), again: [], unsure: false });
}

function addResult({ list, timed, copied }, res) {
  (res.ts ? timed : copied).add(res.text);
  const owner = (res.ts && list.find((o) => o.ids.has(res.link))) || (list.length === 1 ? list[0] : null);
  if (owner) {
    if (!owner.res || (res.ts && !owner.res.ts)) owner.res = res;
    else if (res.ts) owner.again.push(res);
  } else if (res.ts) {
    for (const o of list) if (!o.res?.ts) o.unsure = true;
  }
}

// An id with more than one occurrence, after the timed lines: an untimed result (a copy) is no answer of its own, because
// it has no link and so nothing names its occurrence. It only confirms a timed result with its text: then it gives no
// other occurrence anything. A copy with no such timed result leaves each occurrence with no timed result not sure.
function settleCopies({ list, timed, copied }) {
  if (list.length < 2) return;
  const unknown = [...copied].some((x) => !timed.has(x));
  for (const o of list) {
    if (o.res?.ts) continue;
    o.res = null;
    if (unknown) o.unsure = true;
  }
}

function scan(harness, f) {
  const calls = new Map(); // id -> { list: [{ line, ts, lineId, ids, input, res, again, unsure }], timed, copied }
  let sid = null;
  const lines = readFileSync(f, "utf8").split("\n");
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n];
    if (!line) continue;
    let hit = NAMES.some((x) => line.includes(x)) || n < 3;
    // Also an id whose calls all have a timed result: a later copy counts when the id is used again.
    if (!hit) for (const id of calls.keys()) if (line.includes(id)) { hit = true; break; }
    if (!hit) continue;
    let o;
    try {
      o = JSON.parse(line);
    } catch {
      continue;
    }
    if (n < 3 && o.type === "session" && o.id) sid = o.id; // Pi header
    const m = o.message || {};
    const c = m.content;
    if (m.role === "toolResult" && calls.has(m.toolCallId)) {
      const d = o.details || m.details || {};
      addResult(calls.get(m.toolCallId), { line: n + 1, ts: o.timestamp, link: lineLink(o), answers: d.answers, text: text(c), declined: !!(d.cancelled || m.isError) });
      continue;
    }
    if (!Array.isArray(c)) continue;
    for (const x of c) {
      if (!x || typeof x !== "object") continue;
      if (x.type === "tool_result" && calls.has(x.tool_use_id)) {
        const tur = o.toolUseResult && typeof o.toolUseResult === "object" ? o.toolUseResult : {};
        addResult(calls.get(x.tool_use_id), {
          line: n + 1, ts: o.timestamp, link: lineLink(o), answers: tur.answers, annotations: tur.annotations,
          text: text(x.content), declined: !!x.is_error, // Esc or an interrupt gives is_error
        });
      } else if ((x.type === "tool_use" || x.type === "toolCall") && NAMES.includes(x.name) && x.id) {
        addCall(calls, x.id, { line: n + 1, ts: o.timestamp, lineId: lineId(o), input: x.input || x.arguments || {}, res: null });
      }
    }
  }
  if (!sid && harness === "claude") sid = basename(f, ".jsonl");
  for (const call of calls.values()) settleCopies(call);
  const rows = [];
  // The first occurrence of an id keeps the key `<file>#<id>#<index>`; a later one has `@<n>` after the id.
  for (const [id, { list }] of calls) list.forEach((call, k) => {
    const res = call.res;
    const qs = questionsOf(call.input);
    qs.forEach((q, i) => {
      if (!q || typeof q !== "object") return;
      const opts = Array.isArray(q.options) ? q.options : [];
      const labels = opts.map((o) => String((o && o.label) || ""));
      const recIx = labels.findIndex((l) => /\(Recommended\)\s*$/.test(l)); // only at the end of a label
      const row = {
        type: "question",
        key: `${f}#${id}${k ? `@${k}` : ""}#${i}`,
        session_file: f, call_id: id, qi: i, nq: qs.length, line: call.line,
        asked_at: call.ts || null, harness, session_id: sid,
        header: q.header ?? null, question: String(q.question ?? ""), options: labels,
        multi: !!q.multiSelect,
        recommended: recIx >= 0 ? labels[recIx] : null,
        recommended_description: recIx >= 0 ? String(opts[recIx].description || "") : null,
      };
      const { an, notes, declined } = res ? answerOf(q, i, res) : {};
      const other = call.again.some((r) => {
        const b = answerOf(q, i, r);
        return b.an !== an || b.declined !== declined;
      });
      if (res && !other) {
        row.owner_answer = an;
        if (declined) row.declined = true;
        row.owner_notes = notes;
        row.answered_at = res.ts || null;
      } else if (other || call.unsure) {
        // Two timed results of this use give two answers, or a result of this call id can be the answer of another use.
        row.answer_unsure = true;
      }
      rows.push(row);
    });
  });
  return rows;
}

const t0 = Date.now();
const hours = argHours();
const fl = sessionFiles(hours);
let questions = 0;
let open = 0;
let filesRead = 0;
for (const [harness, f] of fl) {
  let rows;
  try {
    rows = scan(harness, f);
    filesRead++;
  } catch {
    skipped++;
    continue;
  }
  for (const r of rows) {
    questions++;
    if (!("owner_answer" in r)) open++;
    process.stdout.write(JSON.stringify(r) + "\n");
  }
}
process.stdout.write(JSON.stringify({
  type: "summary", files_read: filesRead, files_skipped: skipped,
  claude_files: fl.filter(([k]) => k === "claude").length, pi_files: fl.filter(([k]) => k === "pi").length,
  questions, open_questions: open, hours, seconds: (Date.now() - t0) / 1000,
}) + "\n");
