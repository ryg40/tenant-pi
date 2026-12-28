// Shared by the memory ranker, its gate and the owner popup. Never cache a credential across requests.
import fs, { constants } from "node:fs";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";

export const KEY_ENV = "DECISION_API_KEY";
const MAX_BYTES = 4096;
let lastIgnored = "";

function stamp(stat) {
	if (!stat) return "";
	return `${stat.dev}:${stat.ino}:${stat.uid}:${stat.mode}:${stat.size}:${stat.mtimeNs ?? stat.mtimeMs}:${stat.ctimeNs ?? stat.ctimeMs}`;
}

function statNoFollow(path) {
	try {
		return fs.lstatSync(path, { bigint: true, throwIfNoEntry: false });
	} catch {
		return undefined;
	}
}

function ignored(reason, key = "") {
	const incident = `${reason}|${key}`;
	if (incident !== lastIgnored) {
		lastIgnored = incident;
		console.warn(`decider.key ignored: ${reason}`);
	}
	return false;
}

function setBearer(headers, key) {
	if (typeof key !== "string" || !key) return false;
	headers.Authorization = `Bearer ${key}`;
	return true;
}

const READ_FLAGS = constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK | constants.O_NOCTTY;

function readKey(dir, folder, uid) {
	const parent = fs.fstatSync(folder, { bigint: true });
	if (!parent.isDirectory() || Number(parent.uid) !== uid || (parent.mode & 0o022n)) {
		return ignored("unsafe folder", `${uid}:${stamp(parent)}`);
	}

	// Linux can open relative to the pinned folder. macOS has no procfs. On both systems,
	// recheck the named folder against the still-open descriptor before reading any bytes.
	const base = process.platform === "linux" ? `/proc/self/fd/${folder}` : dir;
	const fd = fs.openSync(join(base, "decider.key"), READ_FLAGS);
	try {
		const current = fs.lstatSync(dir, { bigint: true, throwIfNoEntry: false });
		if (current?.dev !== parent.dev || current.ino !== parent.ino ||
			current.uid !== parent.uid || current.mode !== parent.mode) {
			return ignored("folder changed", `${stamp(parent)}>${stamp(current)}`);
		}

		const stat = fs.fstatSync(fd);
		const fileStamp = stamp(stat);
		if (!stat.isFile()) return ignored("not a regular file", fileStamp);
		if (stat.uid !== uid) return ignored("wrong owner", `${uid}:${fileStamp}`);
		if (stat.mode & 0o077) return ignored("group or other access", fileStamp);
		if (stat.size > MAX_BYTES) return ignored("too large", fileStamp);
		const bytes = Buffer.alloc(stat.size + 1);
		if (fs.readSync(fd, bytes) !== stat.size) return ignored("size changed", fileStamp);
		const line = bytes.toString("utf8", 0, stat.size).replace(/\r?\n$/, "");
		if (/[\r\n\u2028\u2029]/.test(line)) return ignored("multiple lines", fileStamp);
		const key = line.trim();
		if (!key || /[^\x20-\x7e]/.test(key)) return ignored("empty or invalid text", fileStamp);
		return key;
	} finally {
		fs.closeSync(fd);
	}
}

function authorizeFromFile(headers, env) {
	let dir;
	let openedFolder = false;
	try {
		// A supplied environment without HOME or XDG_CONFIG_HOME must not read the process user's file.
		const home = env.HOME || (env === process.env ? homedir() : "");
		const config = isAbsolute(env.XDG_CONFIG_HOME || "") ? env.XDG_CONFIG_HOME
			: isAbsolute(home) ? join(home, ".config") : undefined;
		if (!config) {
			lastIgnored = "";
			return false;
		}
		dir = join(config, "owner-popup");
		const folder = fs.openSync(dir, READ_FLAGS | constants.O_DIRECTORY);
		openedFolder = true;
		let key;
		try {
			key = readKey(dir, folder, process.getuid?.());
		} finally {
			fs.closeSync(folder);
		}
		if (key === false) return false;
		lastIgnored = "";
		return setBearer(headers, key);
	} catch (error) {
		if (error.code === "ENOENT") {
			lastIgnored = "";
			return false;
		}
		const target = openedFolder && error.code !== "ENOTDIR" ? join(dir, "decider.key") : dir;
		const reason = error.code === "ELOOP" ? "symbolic link"
			: error.code === "ENOTDIR" ? "folder is a link or not a folder"
			: "cannot read file";
		return ignored(reason, target ? stamp(statNoFollow(target)) : "");
	}
}

/** Set the bearer header only after the caller checks loopback. An explicit empty key disables lookup. */
export function authorizeDecider(headers, apiKey, env = process.env, keyEnv = KEY_ENV) {
	if (apiKey !== undefined) return setBearer(headers, apiKey);
	return authorizeFromFile(headers, env) || setBearer(headers, env[keyEnv]);
}
