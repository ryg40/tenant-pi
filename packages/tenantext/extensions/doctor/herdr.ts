import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { findSkillScript, missingScriptAdvice } from "../../src/herdr-skill.ts";
import type { Check } from "./checks.ts";

/** Runs one command and gives its standard output. A missing command rejects with the code `ENOENT`. */
export type CommandRunner = (command: string, args: string[], env: NodeJS.ProcessEnv) => Promise<string>;

/** The limit of each Herdr command, the size of the PATH probe of the doctor. */
export const HERDR_TIMEOUT_MS = 3000;

const runCommand: CommandRunner = (command, args, env) => new Promise((resolve, reject) => {
	execFile(command, args, { env, timeout: HERDR_TIMEOUT_MS, maxBuffer: 1024 * 1024 }, (error, stdout) => error ? reject(error) : resolve(stdout));
});

const missing = (error: unknown) => (error as NodeJS.ErrnoException)?.code === "ENOENT";
const reason = (error: unknown): string => {
	const e = error as { killed?: boolean; signal?: string; code?: unknown; message?: string };
	if (e?.killed || e?.signal === "SIGTERM") return `no answer in ${HERDR_TIMEOUT_MS / 1000} s`;
	if (typeof e?.code === "number") return `exit code ${e.code}`;
	return String(e?.message ?? error).split("\n")[0].slice(0, 80);
};

interface HerdrOptions {
	/** The Pi agent directory: `herdr integration status` reads it from `PI_CODING_AGENT_DIR`. */
	dir: string;
	env: NodeJS.ProcessEnv;
	home?: string;
	run?: CommandRunner;
}

/**
 * Read-only checks of the Herdr setup: the version of `herdr` (Herdr 1) and `hc` (herdr-core), the `pi:` line of
 * `herdr integration status`, and the scripts of the herdr skill. They install nothing and start no server.
 */
export async function herdrChecks(options: HerdrOptions): Promise<Check[]> {
	const { dir, env } = options;
	const home = options.home ?? env.HOME ?? homedir();
	const run = options.run ?? runCommand;
	const version = async (command: string): Promise<{ present: boolean; line: string }> => {
		try { return { present: true, line: (await run(command, ["--version"], env)).trim().split("\n")[0] || `${command} (no version line)` }; }
		catch (error) { return missing(error) ? { present: false, line: "" } : { present: true, line: `${command} (version unknown: ${reason(error)})` }; }
	};
	const [herdr, hc] = await Promise.all([version("herdr"), version("hc")]);
	if (!herdr.present && !hc.present) return [{ id: "herdr", status: "info",
		message: "Neither herdr nor hc is on PATH. Herdr is optional; the herdr skill and the herdr-watch extension need it." }];

	const checks: Check[] = [{ id: "herdr", status: "ok", message: [herdr, hc].filter(t => t.present).map(t => t.line).join("; ") }];

	if (herdr.present) {
		const install = `PI_CODING_AGENT_DIR=${dir} herdr integration install pi`;
		let line: string | undefined, failure: string | undefined;
		try { line = (await run("herdr", ["integration", "status"], { ...env, PI_CODING_AGENT_DIR: dir })).split("\n").map(l => l.trim()).find(l => l.startsWith("pi:")); }
		catch (error) { failure = reason(error); }
		const state = line?.slice(3).trim() ?? "";
		if (!line) checks.push({ id: "herdr-pi-integration", status: "info", message: `unknown: ${failure ?? "herdr integration status printed no pi: line"}.` });
		else if (state.startsWith("current")) checks.push({ id: "herdr-pi-integration", status: "ok", message: line });
		else if (state.startsWith("outdated")) checks.push({ id: "herdr-pi-integration", status: "warn", message: `${line}. Update it: ${install}` });
		else if (state.startsWith("not installed")) checks.push({ id: "herdr-pi-integration", status: "info",
			message: `${line}. Install it: ${install}` });
		else checks.push({ id: "herdr-pi-integration", status: "info", message: `unknown: ${line}` });
	}

	const scripts = ["ask.py", "spawn.py"].map(script => findSkillScript(script, env, home));
	const lost = scripts.filter(s => !s.path);
	if (lost.length) checks.push({ id: "herdr-skill", status: "warn",
		message: `Scripts of the herdr skill not found. Searched: ${lost.flatMap(s => s.searched).join(", ")}. ${missingScriptAdvice()}` });
	else {
		const folder = dirname(scripts[0].path!);
		const installed = join(home, ".agents/skills/herdr/scripts");
		// The source of the folder that findSkillScript chose: the core kit takes its own copy also when HERDR_SKILL_DIR is set.
		const source = env.HERDR_SKILL_DIR && folder === join(env.HERDR_SKILL_DIR, "scripts") ? "the folder of HERDR_SKILL_DIR"
			: folder === installed ? "the installed skill" : "the copy of the kit";
		checks.push({ id: "herdr-skill", status: "ok", message: `herdr skill scripts: ${folder} (${source}).` });
	}
	return checks;
}
