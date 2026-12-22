/**
 * The watch row: the running waits of `ask.py` and `watch.py` of the herdr skill in the pane of this session, for
 * example `watch: tenant-pi/worker1 12m`, else undefined. The Pi extensions herdr-watch and goal import this file; the
 * Claude Code panel of the full edition has a byte-equal copy in `claude-code/hooks/` (test/shared.test.ts).
 *
 * The rules match `watchLine()` of the agy ops-footer status line (full edition only): the folder key of
 * `watch_dir` in the skill's `_common.py`, one listing of that folder, and only a regular file (not a link) whose JSON
 * object names its own process ID and a start is a record. A record whose process is gone, or whose start is more than
 * its timeout plus 10 minutes ago, is removed; every other entry is skipped and stays.
 *
 * The module has no `$` and no Node: the panel passes the file system of Claude Code, a test passes `node:fs`.
 */

/** The variables that name the pane and the state folder. */
export type WatchEnv = {
	HC_TERMINAL_ID?: string;
	HERDR_PANE_ID?: string;
	HERDR_SKILL_STATE_DIR?: string;
	XDG_STATE_HOME?: string;
	HOME?: string;
};

/** The file system calls of the row. `list` rejects when the folder cannot be read. */
export type WatchIo = {
	list: (folder: string) => Promise<readonly { name: string; isFile: boolean }[]>;
	read: (path: string) => Promise<string>;
	alive: (pid: number) => Promise<boolean>;
	remove: (path: string) => Promise<void>;
};

const num = (value: unknown): number | undefined =>
	typeof value === "number" && Number.isFinite(value) ? value : undefined;

/**
 * The record folder of this pane, `<state>/watches/<HC_TERMINAL_ID>+<HERDR_PANE_ID>`. Undefined outside a pane, and
 * when no variable names the state folder (no `HERDR_SKILL_STATE_DIR`, `XDG_STATE_HOME` or `HOME`).
 */
export function watchFolder(env: WatchEnv): string | undefined {
	const ids = [env.HC_TERMINAL_ID || "", env.HERDR_PANE_ID || ""];
	if (!ids[0] && !ids[1]) return undefined;
	const base = env.XDG_STATE_HOME || (env.HOME ? `${env.HOME}/.local/state` : "");
	const state = env.HERDR_SKILL_STATE_DIR || (base ? `${base}/herdr-skill` : "");
	if (!state) return undefined;
	return `${state}/watches/${ids.map(id => id.replace(/[^A-Za-z0-9_-]/g, "_")).join("+")}`;
}

/** The age of a wait: `42s`, `12m`, `1h05m`. */
export function watchAge(seconds: number): string {
	if (seconds < 60) return `${Math.floor(seconds)}s`;
	if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
	return `${Math.floor(seconds / 3600)}h${String(Math.floor((seconds % 3600) / 60)).padStart(2, "0")}m`;
}

/** The row text for the records in `folder` at `now` (epoch milliseconds), or undefined when no wait runs. */
export async function watchRow(folder: string, now: number, io: WatchIo): Promise<string | undefined> {
	let entries: readonly { name: string; isFile: boolean }[];
	try {
		entries = (await io.list(folder)).filter(entry => /^\d+\.json$/.test(entry.name));
	} catch {
		return undefined;
	}
	const watches: { name: string; seconds: number }[] = [];
	for (const entry of entries) {
		const path = `${folder}/${entry.name}`;
		let record: { pid?: unknown; started?: unknown; timeout?: unknown; name?: unknown; target?: unknown } | undefined;
		if (entry.isFile) {
			try {
				record = JSON.parse(await io.read(path));
			} catch {
				record = undefined;
			}
		}
		const pid = Number(entry.name.slice(0, -5));
		const started = num(record?.started);
		const timeout = num(record?.timeout);
		if (!record || record.pid !== pid || started === undefined) continue; // Not a record of the skill: never shown, never removed.
		if (!(await io.alive(pid)) || (timeout !== undefined && now / 1000 > started + timeout + 600)) {
			try {
				await io.remove(path);
			} catch {
				// Another run removed it.
			}
			continue;
		}
		const shown = typeof record.name === "string" ? record.name : typeof record.target === "string" ? record.target : "?";
		// eslint-disable-next-line no-control-regex
		watches.push({ name: shown.replace(/[\x00-\x1f\x7f-\x9f]/g, "").slice(0, 40), seconds: Math.max(0, now / 1000 - started) });
	}
	if (!watches.length) return undefined;
	watches.sort((a, b) => b.seconds - a.seconds);
	return `watch: ${watches.length > 3
		? `${watches.length} running, longest ${watchAge(watches[0]?.seconds ?? 0)}`
		: watches.map(w => `${w.name} ${watchAge(w.seconds)}`).join(" · ")}`;
}
