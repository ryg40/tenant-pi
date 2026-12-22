// The append-only JSON line files: `dryrun.jsonl`, `judge.jsonl` and the journal of the store (`journal.jsonl`), mode 0600.
import { closeSync, constants, fchmodSync, fstatSync, openSync, readFileSync, readSync, writeSync } from "node:fs";

/** The objects of a line file, and the count of its broken lines. An absent file has no line. */
export function readLines(path) {
	let text;
	try {
		text = readFileSync(path, "utf8");
	} catch (err) {
		if (err?.code === "ENOENT") return { lines: [], broken: 0 };
		throw new Error(`${path} cannot be read (${err?.code || err?.message})`);
	}
	const lines = [];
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
