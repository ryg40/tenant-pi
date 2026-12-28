// Where the store is, and whether a command may use it. Each command that uses the store of the settings asks here, also
// those in Python (`commandr.mjs` hands them the answer). It imports only the reader of the input folder, so `commandr heavy`
// starts fast and also with a Node that cannot load the core. Nothing here makes or changes a file.
import { accessSync, constants, lstatSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, resolve, sep } from "node:path";

import { defaultDir } from "./reader.mjs";

/**
 * The state root of the own store. A caller that has its own root (the dry run) gives it to `pass` as `root`. A root that
 * is not an absolute path throws: each command would then use another store in each folder that it runs in. The root
 * comes back in one spelling, with no final slash and no `.` or `..` part, so each check and each write sees one path: with
 * `<link>/` or `<link>/.`, a check would follow the link and a check of `<link>` would not.
 */
export function stateRoot(env = process.env) {
	const root = String(env.COMMANDR_STATE_ROOT ?? "").trim() || join(env.HOME || homedir(), ".local", "state", "commandr");
	if (!isAbsolute(root)) throw new Error(`the state root must be an absolute path, not ${JSON.stringify(root.slice(0, 80))} (COMMANDR_STATE_ROOT or HOME)`);
	return resolve(root);
}

// The real path of `path`, also of a path that does not exist yet: the real path of its nearest part that exists, then
// the rest of the path. Null when that part has no real path (a link that points nowhere, a part that is no folder).
function realPath(path) {
	let p = resolve(path), rest = "";
	for (;;) {
		try {
			return join(realpathSync(p), rest);
		} catch (err) {
			let present = true;
			try { present = lstatSync(p, { throwIfNoEntry: false }) !== undefined; } catch { /* present */ }
			if (err?.code !== "ENOENT" || present || dirname(p) === p) return null;
		}
		rest = join(basename(p), rest);
		p = dirname(p);
	}
}

// True when the path `inner` is the path `outer` or lies in it.
const within = (outer, inner) => inner === outer || inner.startsWith(outer.endsWith(sep) ? outer : `${outer}${sep}`);
const codeOf = (err) => String(err?.code || err?.message || err).slice(0, 40);

/**
 * The damage of one store path as a text, or null. An absent path is no damage. A link is damage: a write would follow it
 * out of the store. `append`: the file gets appends in place, so a second name (a hard link) is damage too. The other files
 * are replaced by a rename, and the lock code makes hard links on purpose. `name` is the path in the text.
 */
export function pathDamage(path, name, folder, append = false) {
	let st;
	try {
		st = lstatSync(path);
	} catch (err) {
		return err?.code === "ENOENT" ? null : `${name}: ${codeOf(err)}`;
	}
	if (st.isSymbolicLink()) return `${name} is a link, and a write would follow it: replace it with a ${folder ? "folder" : "file"}`;
	if (folder ? !st.isDirectory() : !st.isFile()) return `${name} is not a ${folder ? "folder" : "regular file"}: move it away`;
	if (append && st.nlink > 1) return `${name} has a second name (a hard link), and a write would change that file too: replace it with a copy`;
	try {
		accessSync(path, constants.R_OK | constants.W_OK | (folder ? constants.X_OK : 0));
	} catch (err) {
		return `${name} cannot be read and written (${codeOf(err)}): fix its mode`;
	}
	return null;
}

/** The damage of the place of a root as a text, or null: it is the input folder, lies in it or holds it, also through a
 *  link of a folder above it. */
export function placeDamage(root, input) {
	const real = realPath(root), other = realPath(input);
	if (real !== null && other !== null && !within(real, other) && !within(other, real)) return null;
	return `the state root ${root} and the input folder ${input} overlap, or one of them has no real path: `
		+ "use a state root apart from the input folder";
}

/** The root of the store of the settings, after its checks: it and the files `names` in it are no links, and it lies apart
 *  from the questions. Else it throws. */
export function checkedRoot(names = []) {
	const root = stateRoot(), top = pathDamage(root, "the state root", true);
	const damage = [top, ...(top ? [] : names.map((name) => pathDamage(join(root, name), name, false))), placeDamage(root, defaultDir())].filter(Boolean);
	if (damage.length) throw new Error(`the store cannot be used: ${damage.join("; ")}`);
	return root;
}
