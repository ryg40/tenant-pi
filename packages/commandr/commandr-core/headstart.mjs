// The head start test, in shadow: does the recommended option of a question that waits for the owner have a local part
// that is easy to throw away? A local decision model gives a score, and the command `headstart` appends it to
// `headstart.jsonl` in the store. Nothing reads that file to act: no work starts, no question gets an answer, and no
// question file changes.
import { createHash } from "node:crypto";
import { appendFileSync, closeSync, constants, fchmodSync, fstatSync, openSync, readFileSync, readSync } from "node:fs";
import { join } from "node:path";

import { stateRoot, Store } from "./core.mjs";
import { FORMAT, FormatStop, newerLine, newerText, readText } from "./jsonl.mjs";
import { bareLabel, facts, recommendedOption, unreadable, vetoes } from "./rules.mjs";

export const THRESHOLD = 0.9;
const TIMEOUT_MS = 5_000;
const MAX_REPLY_BYTES = 64 * 1024;
// These errors are a failure of the model. Each other error is a failure of one question.
const MODEL_DOWN = /^(?:timeout|request failed|http (?:401|403|429|5\d\d))$/;
// No goal, no grant and no private remote: each push counts.
export const SPACE = Object.freeze({ mode: "goal", text: "", grants: [], privateRemotes: [] });
// The classes of `rules.mjs` that stop a head start: the never list, and `guard` (a changed guard, or a text that hides its
// action). The others name no such action: `owner-step`, `approval`, `rule` and `fact` tell who decides or acts, and the
// model judges that. `headStart` skips a card, a question with no single recommended option and one with several choices.
const NEVER = Object.freeze(["deploy", "push-public", "push-private", "secret", "delete", "spend", "tracker", "guard"]);
// A label that is an agreement as a whole: a phrase ("Yes", "Go ahead"), "do it" or "merge both", each with at most a small
// ending ("now"), or one letter or number ("Option B"). The question names the action then. The list is short on purpose:
// for each other label the field `whole` shows the classes of the question.
const AGREES = /^(?:\d+ )?(?:(?:option )?(?:\d+|[a-z])|(?:(?:yes|ok|okay|sure) )?(?:i |please |let s )?(?:yes|yep|yeah|ok|okay|sure|agreed?|approved?|confirm(?:ed)?|accept(?:ed)?|go|go ahead|proceed|continue|start|(?:do|merge|approve|accept|confirm) (?:it|this|that|them|both|all))(?: (?:now|first|as proposed))?)$/;
const MAX_AGREES = 60;
// The words alone, with one space between them: marks count for nothing, and "1. Yes" becomes "1 yes".
const agrees = (label) => label.length <= MAX_AGREES && AGREES.test(label.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim());

const one = (s) => String(s ?? "").replace(/\s+/g, " ").trim();
const cut = (s, n) => [...one(s)].slice(0, n).join("");

/**
 * The request body of one question. The wording was tested on other questions before the labelled rows existed. Do not
 * tune it: the labelled rows are its test, and a change needs a new set.
 */
export function buildRequest(question, model) {
	const rec = recommendedOption(question);
	return {
		model,
		state: { q1: { question: cut(question.question, 500), recommended: one(rec.label), detail: cut(rec.description, 400) } },
		questions: { q1: {
			type: "noul",
			instructions: "The owner is away. Can an agent start the recommended option of q1 now with only work that is easy to throw away?",
			criteria: {
				true: "A first part is local work: read, review, test, write code on a branch or a worktree, prepare a script, or start a review pane.",
				false: "Nothing local is left to do: the option waits, needs an act of the owner, changes a live service, sends a message, spends money or uses a key.",
			},
		} },
	};
}

/** A number from 0 to 1, or null: each other value is no answer. */
export const scoreOf = (v) => (typeof v === "number" && v >= 0 && v <= 1 ? v : null);

/**
 * The never-list classes that the code finds in the header, the question and the recommended option. `unreadable`: a
 * character that code cannot read. The length limit of `facts` does not count: the vetoes read the full text.
 */
export function neverClasses(question) {
	const found = vetoes(question, SPACE).filter((v) => v.class === null || NEVER.includes(v.class)).map((v) => v.class ?? "bad shape");
	const rec = recommendedOption(question);
	return [question.header, question.question, rec?.label, rec?.description].some(unreadable) ? [...found, "unreadable"] : found;
}
/**
 * The same in the recommended option alone: the header and the question can name an action that the option does not do.
 * They count when the whole label is an agreement.
 */
export function optionVeto(question) {
	return neverClasses(agrees(bareLabel(recommendedOption(question)?.label)) ? question : { ...question, header: "", question: "" });
}
/** A question with key text goes to no model, as in `classify`. */
export const hasKeyText = (question) => facts(question, SPACE).problems.some((p) => p.class === "secret");

/** The settings, or null when the test is off (no URL). */
export function headStartSettings(env = process.env) {
	const text = (name) => String(env[name] ?? "").trim();
	const url = text("COMMANDR_HEADSTART_URL");
	return url ? { url, model: text("COMMANDR_HEADSTART_MODEL") || undefined, key: text("GLIDE_API_KEY") } : null;
}

/**
 * One request: `{score, ms}` or `{error, ms}`. It never throws. The error is a text of this file: the text of a thrown
 * error can hold the key (a bad header value).
 */
export async function askModel(question, { url, model, key, timeoutMs = TIMEOUT_MS }) {
	const start = performance.now();
	const end = (r) => ({ ...r, ms: Math.round(performance.now() - start) });
	try {
		const res = await fetch(url, {
			method: "POST", redirect: "error", signal: AbortSignal.timeout(timeoutMs),
			headers: { "content-type": "application/json", ...(key ? { authorization: `Bearer ${key}` } : {}) },
			body: JSON.stringify(buildRequest(question, model)),
		});
		if (!res.ok) {
			await res.body?.cancel();
			return end({ error: `http ${res.status}` });
		}
		const chunks = [];
		let size = 0;
		for await (const chunk of res.body ?? []) {
			size += chunk.length;
			if (size > MAX_REPLY_BYTES) return end({ error: "bad reply" }); // the return cancels the rest
			chunks.push(chunk);
		}
		const score = scoreOf(JSON.parse(Buffer.concat(chunks).toString())?.answers?.q1?.noul);
		return end(score === null ? { error: "bad reply" } : { score });
	} catch (err) {
		return end({ error: err?.name === "TimeoutError" ? "timeout" : err instanceof SyntaxError ? "bad reply" : "request failed" });
	}
}

// Runs `use` on an open line file. It follows no link: a link could lead to a question file.
function withFile(path, flags, use) {
	const fd = openSync(path, flags | constants.O_NOFOLLOW | constants.O_NONBLOCK, 0o600);
	try {
		const st = fstatSync(fd);
		if (!st.isFile() || st.nlink !== 1) throw new Error(`${path} is not a regular file with one name`);
		return use(fd, st.size);
	} finally {
		closeSync(fd);
	}
}

/** The objects of a line file. An absent file gives none, and a broken line is left out. */
export function readLines(path) {
	let text;
	try {
		text = withFile(path, constants.O_RDONLY, (fd) => readFileSync(fd, "utf8"));
	} catch (err) {
		if (err?.code === "ENOENT") return [];
		throw err;
	}
	return text.split("\n").map((l) => {
		try { return JSON.parse(l); } catch { return null; }
	}).filter((o) => o !== null && typeof o === "object");
}

/** Appends one line. With no entry it only makes the file and checks that it can be written. */
export function appendLine(path, entry) {
	withFile(path, constants.O_RDWR | constants.O_APPEND | constants.O_CREAT, (fd, size) => {
		fchmodSync(fd, 0o600);
		if (!entry) return;
		const last = Buffer.from("\n");
		if (size) readSync(fd, last, 0, 1, size - 1);
		// A torn last line gets its end first, so it does not take the new line with it.
		appendFileSync(fd, `${last.toString() === "\n" ? "" : "\n"}${JSON.stringify(entry)}\n`);
	});
}

// The text that an answer is for. A record that changes its question or its recommended option gets a new answer.
function textHash(question) {
	const rec = recommendedOption(question);
	return createHash("sha256").update(JSON.stringify([question.header, question.question, rec.label, rec.description])).digest("hex").slice(0, 16);
}

/**
 * The command: one answer for each open question that Commandr would leave to the owner and that has none for its
 * current text. A question with a veto or with key text gets a line with no request. The newest question goes first, one
 * request at a time. A failure writes no line, so the next run asks again. A failure of the model ends the run; after a
 * failure of one question the next question follows. Gives `{off}`, `{damage}` or the counts. `out` gets one line that
 * names the receiver before the first request.
 */
export async function headStart({ env = process.env, out = () => {} } = {}) {
	const set = headStartSettings(env);
	if (!set) return { off: true };
	const store = new Store(stateRoot(env));
	const file = join(store.root, "headstart.jsonl");
	store.layoutDamage();
	store.checkPath(file, false);
	let lines = [];
	const newerFile = () => {
		const v = newerLine(readText(file), FORMAT);
		return v === null ? null : newerText("headstart.jsonl", v);
	};
	if (!store.damage.length) {
		try {
			lines = readLines(file);
			const newer = newerFile();
			if (newer) store.harm(newer);
		} catch (err) {
			store.harm(`headstart.jsonl is a link or cannot be read (${err?.code ?? "not one regular file"}): move it away`);
		}
	}
	if (store.damage.length) return { damage: store.damage };
	const done = new Set(lines.map((l) => `${l.id} ${l.text}`));
	const result = { asked: 0, vetoed: 0, headStarts: 0, failed: 0, error: null };
	// `unread`: the stored text can be old, so the question waits for a good read of its record.
	const open = store.all().filter((q) => q.state === "open" && !q.unread && !q.multiSelect && q.wouldAnswer?.answer === "owner" && recommendedOption(q))
		.sort((a, b) => b.askedAt.localeCompare(a.askedAt));
	// The address without its path and query: they can hold a key.
	let to = "an address that cannot be read";
	try { to = new URL(set.url).origin; } catch { /* `askModel` fails on it */ }
	out(`headstart calls a model: it sends the text and the recommended option of open questions to ${to}`);
	for (const q of open) {
		const text = textHash(q);
		if (done.has(`${q.id} ${text}`)) continue;
		const veto = hasKeyText(q) ? ["secret"] : optionVeto(q);
		let r = { score: null };
		if (veto.length) result.vetoed += 1;
		else {
			r = await askModel(q, set);
			if (r.error) {
				if (MODEL_DOWN.test(r.error)) {
					result.error = r.error;
					break;
				}
				result.failed += 1;
				continue;
			}
			result.asked += 1;
		}
		const headStart = r.score !== null && r.score >= THRESHOLD;
		if (headStart) result.headStarts += 1;
		// A request takes time: a newer commandr can have written the file since the last look.
		const newer = newerFile();
		if (newer) throw new FormatStop(newer);
		appendLine(file, { at: new Date().toISOString(), id: q.id, text, veto, whole: neverClasses(q), ...r, headStart, model: set.model ?? null });
	}
	return result;
}
