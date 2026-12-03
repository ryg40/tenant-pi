import { existsSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/** The scripts folder of the herdr skill in this kit. */
export const KIT_HERDR_SCRIPTS = fileURLToPath(new URL("../skills/herdr/scripts", import.meta.url));

const realOrSelf = (path: string) => { try { return realpathSync(path); } catch { return path; } };

/**
 * A script of the herdr skill: `HERDR_SKILL_DIR` alone when it is set, else the installed skill, else the kit copy.
 * The installed skill drops out when it resolves into the kit copy, as the link of install.sh does; a real directory stays first.
 * No Pi import, so the doctor CLI and the herdr-watch extension use this one function.
 */
export function findSkillScript(script: string, env: NodeJS.ProcessEnv = process.env, home = homedir(), kitScripts = KIT_HERDR_SCRIPTS): { path?: string; searched: string[] } {
	const installed = join(home, ".agents/skills/herdr/scripts");
	const dirs = env.HERDR_SKILL_DIR ? [join(env.HERDR_SKILL_DIR, "scripts")]
		: realOrSelf(installed) === realOrSelf(kitScripts) ? [kitScripts] : [installed, kitScripts];
	const searched = dirs.map(dir => join(dir, script));
	return { path: searched.find(file => existsSync(file)), searched };
}
