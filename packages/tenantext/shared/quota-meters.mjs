import { randomUUID } from "node:crypto";
import { closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readFileSync, realpathSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { isAbsolute, join, resolve } from "node:path";

const parts = [".local", "state", "tenant-pi", "quota-meters"];
const unsafe = () => { throw new Error("Unsafe meter path or preference"); };
const flags = constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK;

// Walk fixed components only. On Linux keep each parent pinned while opening its child.
export function withUserDir(home, components, create, task) {
	if (!home || !isAbsolute(home) || home.split("/").includes("..") || realpathSync(home) !== resolve(home)) unsafe();
	let fd, dir = home;
	try {
		for (const part of ["", ...components]) {
			const path = join(dir, part);
			if (create && part) {
				try { mkdirSync(path, { mode: 0o700 }); } catch (error) { if (error.code !== "EEXIST") throw error; }
			}
			const next = openSync(path, flags | constants.O_DIRECTORY);
			if (fd !== undefined) closeSync(fd);
			fd = next;
			const info = fstatSync(fd);
			if (info.uid !== process.geteuid() || (info.mode & 0o022)) unsafe();
			dir = process.platform === "linux" ? `/proc/self/fd/${fd}` : path;
		}
		return task(dir);
	} finally { if (fd !== undefined) closeSync(fd); }
}

function filename(provider, slot) {
	if (!["claude", "codex"].includes(provider) || !["1", "2", "3"].includes(slot)) unsafe();
	return `${provider}-${slot}.json`;
}

function checkFile(info) {
	if (!info.isFile() || info.uid !== process.geteuid() || info.nlink !== 1 || (info.mode & 0o7177) || info.size > 1024) unsafe();
}

function read(path, retries = 3) {
	const info = lstatSync(path, { throwIfNoEntry: false });
	if (!info) return "default";
	if (!info.isFile()) unsafe();
	const fd = openSync(path, flags);
	try {
		// A concurrent command may replace the file between stat and open. Validate the opened file itself.
		const file = fstatSync(fd);
		if (file.nlink === 0 && retries) return read(path, retries - 1);
		checkFile(file);
		// One boolean only. Reject duplicate keys rather than letting the last one win.
		const raw = readFileSync(fd, "utf8");
		const value = JSON.parse(raw);
		if (typeof value?.enabled !== "boolean" || Object.keys(value).length !== 1 || raw.indexOf(":") !== raw.lastIndexOf(":")) unsafe();
		return value.enabled ? "enabled" : "disabled";
	} finally { closeSync(fd); }
}

export function meterState(provider, slot, home = process.env.HOME) {
	try {
		const name = filename(provider, slot);
		return withUserDir(home, parts, false, dir => read(join(dir, name)));
	} catch (error) { return error.code === "ENOENT" ? "default" : "invalid"; }
}

export function meterEnabled(provider, slot, home) {
	const state = meterState(provider, slot, home);
	return state === "default" || state === "enabled";
}

// Match the footer identity, not a label or the index in a sparse settings array.
export function codexMeterEnabled(provider, home) {
	const slot = provider === "openai-codex" ? "1" : /^openai-codex-([123])$/.exec(provider)?.[1];
	return !slot || meterEnabled("codex", slot, home);
}

export function setMeter(provider, slot, enabled, home = process.env.HOME) {
	const name = filename(provider, slot);
	if (typeof enabled !== "boolean") unsafe();
	withUserDir(home, parts, true, dir => {
		const path = join(dir, name);
		if (read(path) === (enabled ? "enabled" : "disabled")) return;
		writePrivateJson(path, { enabled }, () => read(path));
	});
}

// One exclusive file in the destination folder. Failure cannot remove someone else's temporary.
export function writePrivateJson(path, value, recheck) {
	const tmp = `${path}.${randomUUID()}.tmp`;
	const fd = openSync(tmp, "wx", 0o600);
	try {
		try { writeFileSync(fd, JSON.stringify(value) + "\n"); } finally { closeSync(fd); }
		recheck?.();
		renameSync(tmp, path);
	} catch (error) {
		try { unlinkSync(tmp); } catch { /* Best effort. */ }
		throw error;
	}
}
