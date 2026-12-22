// Read-only reader of the Herdr app request folder (`~/.local/state/herdr-app/chat-requests/`).
// It imports only `node:` modules. For another machine the core sends this text with one print line
// (`remoteScript` in core.mjs) to `hc exec --on <machine> -i -- node --input-type=module -`. That
// prints one JSON object: { ok, dir, entries: [{ name, text } | { name, error }] }.
// It never writes, renames or deletes a file, and it never makes the folder.
import { closeSync, constants, fstatSync, openSync, readdirSync, readSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

// Only the request records. Answer, receipt and temporary files of the writer are not questions.
export const RECORD_RE = /^req_[0-9a-f]{32}\.json$/;
// The writer limits a record to 16,384 bytes. A larger file is not a record of the writer.
export const MAX_BYTES = 65_536;

/**
 * The default input folder on this machine, in one spelling (no final slash, no `.` or `..` part): the read and the check
 * that the state root lies apart from it (`Store.placeDamage`) see one path.
 */
export function defaultDir(env = process.env) {
	const root = String(env.COMMANDR_REQUESTS_ROOT ?? "").trim();
	return resolve(root || join(env.HOME || homedir(), ".local", "state", "herdr-app", "chat-requests"));
}

// One record file, opened read-only with no symlink and no block on a FIFO.
function readOne(path) {
	const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
	try {
		const st = fstatSync(fd);
		if (!st.isFile()) throw new Error("not a regular file");
		if (st.size > MAX_BYTES) throw new Error("file too large");
		const buf = Buffer.alloc(Math.min(st.size, MAX_BYTES) + 1);
		let len = 0;
		for (let n = 1; n > 0 && len < buf.length; len += n) n = readSync(fd, buf, len, buf.length - len, len);
		if (len > MAX_BYTES) throw new Error("file too large");
		return buf.subarray(0, len).toString("utf8");
	} finally {
		closeSync(fd);
	}
}

/**
 * All record files of `dir`. A missing folder gives `{ ok: true, entries: [] }`: no question is open.
 * A folder that cannot be listed gives `{ ok: false, error }`. A file that cannot be read gives `{ name, error }`.
 */
export function readFolder(dir) {
	let names;
	try {
		names = readdirSync(dir);
	} catch (err) {
		if (err?.code === "ENOENT") return { ok: true, dir, entries: [] };
		return { ok: false, dir, error: String(err?.code || err?.message || err), entries: [] };
	}
	const entries = [];
	for (const name of names.sort()) {
		if (!RECORD_RE.test(name)) continue;
		try {
			entries.push({ name, text: readOne(join(dir, name)) });
		} catch (err) {
			// The file went away between the list and the read: no entry.
			if (err?.code === "ENOENT") continue;
			entries.push({ name, error: String(err?.code || err?.message || err) });
		}
	}
	return { ok: true, dir, entries };
}
