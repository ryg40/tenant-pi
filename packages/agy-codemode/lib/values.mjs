// The values of `env` and `headers` in <profile>/mcp.json, resolved as Pi resolves them
// (packages/coding-agent/src/core/resolve-config-value.ts of Pi): a value that starts with `!` is a shell
// command and resolves to its trimmed output; another value is a template where `${NAME}` and `$NAME` are
// environment values, `$$` is `$` and `$!` is `!`. A missing variable, a failed command or empty output
// gives no value, and the server does not connect. The values stay in this process: a script never sees one.
// Pi runs the command with execSync; this server runs it with spawn, so that the command does not hold the event loop:
// the time limit and the cancel of a request do not wait for it, and close() of lib/upstreams.mjs ends it.
//
// Each resolved value is a secret of the server (class Secrets): before a free text goes back to agy, the server
// replaces each such value with SECRET_MARK.
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
const NAME_PREFIX = /^[A-Za-z_][A-Za-z0-9_]*/;

function parseTemplate(text) {
	const parts = [];
	const literal = (value) => {
		if (!value) return;
		const last = parts.at(-1);
		if (last?.type === "literal") last.value += value;
		else parts.push({ type: "literal", value });
	};
	let index = 0;
	while (index < text.length) {
		const dollar = text.indexOf("$", index);
		if (dollar < 0) {
			literal(text.slice(index));
			break;
		}
		literal(text.slice(index, dollar));
		const next = text[dollar + 1];
		if (next === "$" || next === "!") {
			literal(next);
			index = dollar + 2;
			continue;
		}
		if (next === "{") {
			const end = text.indexOf("}", dollar + 2);
			if (end < 0) {
				literal("$");
				index = dollar + 1;
				continue;
			}
			const name = text.slice(dollar + 2, end);
			if (NAME.test(name)) parts.push({ type: "env", name });
			else literal(text.slice(dollar, end + 1));
			index = end + 1;
			continue;
		}
		const match = text.slice(dollar + 1).match(NAME_PREFIX);
		if (match) {
			parts.push({ type: "env", name: match[0] });
			index = dollar + 1 + match[0].length;
			continue;
		}
		literal("$");
		index = dollar + 1;
	}
	return parts;
}

// A value shorter than this is no secret for the redaction: a short value (a flag such as "1" or "false", a port)
// would also replace the same normal word in a result.
export const MIN_SECRET_CHARS = 8;
export const SECRET_MARK = "[secret removed]";
// The time limit of a `!` command, as in Pi.
const COMMAND_TIMEOUT_MS = 10_000;
// The most output of a `!` command that the server keeps; a longer output gives no value (as the maxBuffer of execSync).
const COMMAND_MAX_BYTES = 1024 * 1024;

/** The secret values of the server, and their replacement in each text that goes back to agy. */
export class Secrets {
	/** @param options.keep the public words of the server (its tool names): a value that is part of one is no secret. */
	constructor({ keep = [] } = {}) {
		this.keep = keep;
		this.values = new Set();
		this.ordered = [];
	}

	/** Add one resolved value, each word of it (the token of "Bearer <token>") and its JSON-escaped form. */
	add(value) {
		if (typeof value !== "string") return;
		const forms = [value, ...value.split(/\s+/), JSON.stringify(value).slice(1, -1)];
		let changed = false;
		for (const form of forms) {
			if (form.length < MIN_SECRET_CHARS || this.values.has(form)) continue;
			if (this.keep.some((word) => word.includes(form))) continue;
			this.values.add(form);
			changed = true;
		}
		// The longest value first, so that a value that holds another one is replaced whole.
		if (changed) this.ordered = [...this.values].sort((a, b) => b.length - a.length);
	}

	/** The text with each secret value replaced by SECRET_MARK. */
	redact(text) {
		if (typeof text !== "string" || this.ordered.length === 0) return text;
		let result = text;
		for (const value of this.ordered) {
			if (result.includes(value)) result = result.split(value).join(SECRET_MARK);
		}
		return result;
	}

	/** A copy of a JSON value with each string redacted (keys stay). */
	redactDeep(value) {
		if (typeof value === "string") return this.redact(value);
		if (Array.isArray(value)) return value.map((item) => this.redactDeep(item));
		if (typeof value === "object" && value !== null) {
			return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, this.redactDeep(item)]));
		}
		return value;
	}
}

/** A value of `env` or `headers` that does not resolve. The message names the entry and the variable, never a value. */
export class ValueError extends Error {}

/**
 * The standard output of a shell command, or "" when it fails, ends with another code than 0, writes more than
 * COMMAND_MAX_BYTES, runs longer than COMMAND_TIMEOUT_MS or signal aborts. It never blocks the event loop. The
 * command runs in its own process group: the time limit and the abort end the shell and each child of it (SIGKILL).
 */
function commandOutput(command, signal) {
	return new Promise((done) => {
		if (signal?.aborted) {
			done("");
			return;
		}
		const child = spawn(command, { shell: true, detached: true, stdio: ["ignore", "pipe", "ignore"] });
		const chunks = [];
		let size = 0;
		const finish = (output) => {
			clearTimeout(timer);
			signal?.removeEventListener("abort", stop);
			done(output);
		};
		const stop = () => {
			try {
				process.kill(-child.pid, "SIGKILL");
			} catch {
				// No process group (Windows), or it has ended: the shell only.
				child.kill("SIGKILL");
			}
			finish("");
		};
		const timer = setTimeout(stop, COMMAND_TIMEOUT_MS);
		signal?.addEventListener("abort", stop, { once: true });
		child.stdout.on("data", (chunk) => {
			size += chunk.length;
			if (size > COMMAND_MAX_BYTES) stop();
			else chunks.push(chunk);
		});
		child.on("error", () => finish(""));
		child.on("close", (code) => finish(code === 0 ? Buffer.concat(chunks).toString("utf8") : ""));
	});
}

/**
 * The value of one `env` or `headers` entry. Rejects with a ValueError that names the entry and the variable or the
 * command, never a value. options.secrets gets the value and each environment value in it; an abort of
 * options.signal ends a `!` command.
 */
export async function resolveValue(text, description, { env = process.env, secrets, signal } = {}) {
	if (text.startsWith("!")) {
		const output = (await commandOutput(text.slice(1), signal)).trim();
		if (!output) throw new ValueError(`${description}: the command of the value gave no output`);
		secrets?.add(output);
		return output;
	}
	let value = "";
	const missing = [];
	for (const part of parseTemplate(text)) {
		if (part.type === "literal") value += part.value;
		else if (env[part.name]) {
			value += env[part.name];
			secrets?.add(env[part.name]);
		} else missing.push(part.name);
	}
	if (missing.length > 0) throw new ValueError(`${description}: the environment variable ${missing.join(", ")} is not set`);
	secrets?.add(value);
	return value;
}

/** Each value of a name-to-value map resolved, one after the other; undefined for no map. See resolveValue. */
export async function resolveValues(map, description, options = {}) {
	if (!map) return undefined;
	const resolved = {};
	for (const [key, text] of Object.entries(map)) resolved[key] = await resolveValue(text, `${description} "${key}"`, options);
	return resolved;
}

/** `~` and a leading `~/` name the home folder, as in Pi (`command`, `args` and `cwd` only). */
export function expandHome(value) {
	if (value === "~") return homedir();
	return value.startsWith("~/") ? join(homedir(), value.slice(2)) : value;
}
