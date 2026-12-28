// The append-only JSON line files: `dryrun.jsonl`, `judge.jsonl` and the journal of the store (`journal.jsonl`), mode 0600.
// The format rule of all stores is here too (`isNewer`).
import { closeSync, constants, fchmodSync, fstatSync, openSync, readFileSync, readSync, writeSync } from "node:fs";

/** The format of each store file and line that holds no field `v`, and the newest one that this program knows of these kinds. */
export const FORMAT = 1;
/**
 * True for a record of a newer format than `known`: its field `v` is a larger number. A program that finds one stops
 * before it writes, because it could drop or move what it does not know. A record with no `v` has the format 1.
 */
export const isNewer = (o, known = FORMAT) => o !== null && typeof o === "object" && typeof o.v === "number" && o.v > known;
/** The stop text for a file of a newer format. */
export const newerText = (name, v, known = FORMAT) => `${name} has the format ${v}, and this commandr knows ${known} at most: use the newer commandr`;

/** The error of a command that stops because of the format of a store. A loop ends on it and does not try again. */
export class FormatStop extends Error {}

// The key `v` in a JSON text. `\u0076` is its only other spelling.
const KEY = /"(?:v|\\u0076)"/;
// A text that is cut or broken still shows its format when it starts with it, as each writer here does.
const START_FORMAT = new RegExp(`^\\s*\\{\\s*${KEY.source}\\s*:\\s*(\\d+)`);
/** The format of the one record in `text` when it is newer than `known`, else null. */
export function newerRecord(text, known) {
	let v;
	try {
		const o = JSON.parse(text);
		v = isNewer(o, known) ? o.v : null;
	} catch {
		v = Number(START_FORMAT.exec(text)?.[1] ?? 0);
	}
	return v !== null && v > known ? v : null;
}
/** The first format in the line file `text` that is newer than `known`, else null. It looks at each line. */
export function newerLine(text, known) {
	for (const l of text.split("\n")) {
		const v = KEY.test(l) ? newerRecord(l, known) : null;
		if (v !== null) return v;
	}
	return null;
}

/** The whole text of a store file, or "" for an absent one. A file that cannot be read throws. */
export function readText(path) {
	try {
		return readFileSync(path, "utf8");
	} catch (err) {
		if (err?.code === "ENOENT") return "";
		throw new Error(`${path} cannot be read (${err?.code || err?.message})`);
	}
}

/** The objects of a line file, and the count of its broken lines. An absent file has no line. */
export function readLines(path) {
	const text = readText(path), lines = [];
	let broken = 0;
	for (const l of text.split("\n")) {
		if (!l) continue;
		let o = null;
		try { o = JSON.parse(l); } catch { /* broken */ }
		if (o !== null && typeof o === "object" && !Array.isArray(o)) lines.push(o);
		else broken += 1;
	}
	return { lines, broken };
}

/**
 * Appends one line of text (no line break in it) with one write. A file that ends in a half line (a full disk, a power
 * loss) gets a line break first, so the new line stays whole. A write that does not take the whole line throws. A symbolic
 * link at `path` throws (`ELOOP`). The open file must be a regular file with one name: a hard link can be a file outside
 * the store. The mode 0600 is set through the open file, after this check.
 */
export function appendText(path, line) {
	const fd = openSync(path, constants.O_RDWR | constants.O_APPEND | constants.O_CREAT | constants.O_NOFOLLOW | constants.O_NONBLOCK, 0o600);
	try {
		const st = fstatSync(fd), { size } = st, last = Buffer.alloc(1);
		if (!st.isFile() || st.nlink !== 1) throw new Error(`${path} is not a regular file with one name`);
		fchmodSync(fd, 0o600);
		const torn = size > 0 && readSync(fd, last, 0, 1, size - 1) === 1 && last[0] !== 10;
		const text = Buffer.from(`${torn ? "\n" : ""}${line}\n`);
		if (writeSync(fd, text) !== text.length) throw new Error("a line was not written whole");
	} finally {
		closeSync(fd);
	}
}

/** Appends one JSON line (`appendText`). */
export function appendLine(path, value) {
	appendText(path, JSON.stringify(value));
}
