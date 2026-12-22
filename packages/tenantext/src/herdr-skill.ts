import { existsSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/** The scripts folder of the herdr skill in this kit. */
export const KIT_HERDR_SCRIPTS = fileURLToPath(new URL("../skills/herdr/scripts", import.meta.url));

const realOrSelf = (path: string) => { try { return realpathSync(path); } catch { return path; } };

/** The marker files of a scripts folder that name the kit edition (`src/edition.ts`): one flag for claude, one for agy. */
const markers = (scripts: string) => ["claude", "agy"].map(harness => existsSync(join(scripts, `harness_${harness}.py`)));

/**
 * A script of the herdr skill. A kit without a harness of the full edition (the core) uses its own copy alone, also with
 * `HERDR_SKILL_DIR`: a skill folder of a full install or of an older kit (which has no marker files) would start claude or agy.
 * The full edition takes `HERDR_SKILL_DIR` alone when it is set, else the installed skill, else the kit copy; the installed
 * skill drops out when it resolves into the kit copy, as the link of install.sh does, and a real directory stays first.
 * No Pi import, so the doctor CLI and the herdr-watch extension use this one function.
 */
/** The advice for a missing script: the core uses its own copy alone, so only a restore of that copy helps there. */
export function missingScriptAdvice(kitScripts = KIT_HERDR_SCRIPTS): string {
	return markers(kitScripts).includes(false)
		? "Restore the bundled scripts of the kit (skills/herdr/scripts of the tenantext package), for example with a new pull of the kit."
		: "Set HERDR_SKILL_DIR to the skill directory or install the herdr skill.";
}

export function findSkillScript(script: string, env: NodeJS.ProcessEnv = process.env, home = homedir(), kitScripts = KIT_HERDR_SCRIPTS): { path?: string; searched: string[] } {
	const installed = join(home, ".agents/skills/herdr/scripts");
	const dirs = markers(kitScripts).includes(false) ? [kitScripts]
		: env.HERDR_SKILL_DIR ? [join(env.HERDR_SKILL_DIR, "scripts")]
		: realOrSelf(installed) === realOrSelf(kitScripts) ? [kitScripts] : [installed, kitScripts];
	const searched = dirs.map(dir => join(dir, script));
	return { path: searched.find(file => existsSync(file)), searched };
}
