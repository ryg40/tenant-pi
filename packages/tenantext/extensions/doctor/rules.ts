import { existsSync, lstatSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { EDITION_HARNESSES, hasHarness, type Harness } from "../../src/edition.ts";
import { RULES_BLOCK } from "../../src/rules.ts";
import { loadSettings } from "../../src/settings.ts";
import { buildInventory, readFiles } from "../resources/inventory.ts";
import type { Check } from "./checks.ts";

interface RulesOptions {
	/** The Pi agent directory. */
	dir: string;
	cwd: string;
	env: NodeJS.ProcessEnv;
	home?: string;
	/** The harnesses of the kit edition. The core edition holds only Pi. */
	harnesses?: readonly Harness[];
}

type Row = Omit<Check, "id" | "fix">;

const PLUGIN = "tenantext@tenantext";
const PLUGIN_SOURCE = resolve(import.meta.dirname, "../..", "claude-code");
const HOOK_SCRIPT = "session-start.mjs";

const record = (value: unknown): Record<string, unknown> => value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const list = (value: unknown): unknown[] => Array.isArray(value) ? value : [];
const read = (path: string): string | undefined => { try { return readFileSync(path, "utf8"); } catch { return undefined; } };
const readJson = (path: string): Record<string, unknown> => { try { return record(JSON.parse(readFileSync(path, "utf8"))); } catch { return {}; } };
const holdsBlock = (path: string): boolean => read(path)?.includes(RULES_BLOCK) ?? false;

/** Pi: the tenantext extension that the settings of the profile and of the project load. */
function piRow({ dir, cwd, env, home = env.HOME ?? homedir() }: RulesOptions): Row {
	const settings = join(dir, "tenantext", "settings.json");
	if (!loadSettings(settings).rules) return { status: "info", message: `off for new sessions (rules: false in ${settings}).` };
	const dirs = { agentDir: dir, projectDir: join(cwd, ".pi"), homeDir: home };
	let roots: string[];
	try {
		roots = buildInventory(dirs, readFiles(dirs))
			.filter(item => item.kind === "extension" && item.enabled && item.path?.endsWith(["", "extensions", "tenantext", "index.ts"].join(sep)))
			.map(item => resolve(item.path!, "../../.."));
	} catch (error) { return { status: "warn", message: `unknown: ${error instanceof Error ? error.message : String(error)}` }; }
	if (!roots.length) return { status: "warn", message: `the settings in ${dir} load no tenantext extension, so new sessions get no rule block.` };
	const old = roots.filter(root => !holdsBlock(join(root, "src", "rules.ts")));
	if (old.length) return { status: "warn", message: `the rule block in ${old.join(", ")} differs from this doctor. Update that checkout, then run /reload.` };
	return { status: "ok", message: `on, current, loaded from ${roots.join(", ")}.` };
}

/** The hook events that run the rule script in a `hooks.json`. */
function ruleEvents(plugin: string): string[] {
	return Object.entries(record(readJson(join(plugin, "hooks", "hooks.json")).hooks))
		.filter(([, groups]) => list(groups).some(group => list(record(group).hooks).some(hook => String(record(hook).command).includes(HOOK_SCRIPT))))
		.map(([event]) => event);
}

/** Claude Code: each installed copy of the plugin, for the user and for a project. The plugin cache keeps old copies after a pull. */
function claudeRow({ cwd, env, home = env.HOME ?? homedir() }: RulesOptions): Row {
	const config = env.CLAUDE_CONFIG_DIR || join(home, ".claude");
	const settings = join(env.TENANTEXT_CLAUDE_DIR ?? join(config, "tenantext"), "settings.json");
	const copies = list(record(readJson(join(config, "plugins", "installed_plugins.json")).plugins)[PLUGIN]).map(record)
		.filter(copy => typeof copy.installPath === "string" && (typeof copy.projectPath !== "string" || existsSync(copy.projectPath)));
	if (!copies.length) return { status: "info", message: `the plugin ${PLUGIN} is not installed in ${config}, so Claude Code gets no rule block.` };
	if (readJson(settings).rules === false) return { status: "info", message: `off (rules: false in ${settings}).` };

	const switchIn = (path: string) => record(readJson(path).enabledPlugins)[PLUGIN];
	const wanted = ruleEvents(PLUGIN_SOURCE);
	// The switches of the current project also decide for the user copy, unless the project has its own copy.
	const here = copies.some(copy => copy.projectPath === cwd) ? undefined : cwd;
	const faults: string[] = [], good: string[] = [], disabled: string[] = [];
	for (const copy of copies) {
		const path = String(copy.installPath);
		const project = typeof copy.projectPath === "string" ? copy.projectPath : undefined;
		const name = `${project ? `copy of project ${project}` : "user copy"} ${path}`;
		const folder = project ?? here;
		const files = [...folder ? ["settings.local.json", "settings.json"].map(file => join(folder, ".claude", file)) : [], join(config, "settings.json")];
		const file = files.find(file => switchIn(file) !== undefined);
		if (!file || switchIn(file) !== true) { disabled.push(file ? `${name} (in ${file})` : name); continue; }
		const events = ruleEvents(path);
		const missing = wanted.filter(event => !events.includes(event));
		if (!holdsBlock(join(path, "scripts", "rules.mjs"))) faults.push(`old ${name}`);
		else if (!existsSync(join(path, "scripts", HOOK_SCRIPT))) faults.push(`${name} has no scripts/${HOOK_SCRIPT}`);
		else if (missing.length) faults.push(`${name} has no rule hook for ${missing.join(", ")}`);
		else good.push(name);
	}
	if (faults.length) return { status: "warn", message: `${faults.join("; ")}. Update each copy: claude plugin marketplace update tenantext, then claude plugin update ${PLUGIN} --scope user, or --scope project in the project folder. Then start a new session.` };
	if (disabled.length) return { status: "info", message: `the plugin is disabled: ${disabled.join("; ")}.${good.length ? ` On and current: ${good.join("; ")}.` : ""}` };
	return { status: "ok", message: `on, current: ${good.join("; ")}.` };
}

/** agy: the rule file. An own file with `trigger: manual` is the switch for off. */
function agyRow({ env, home = env.HOME ?? homedir() }: RulesOptions): Row {
	const rules = join(home, ".gemini", "config", "rules");
	const path = join(rules, "style.md");
	const text = read(path);
	const link = "Install the kit again with the module agy to set the link.";
	if (text === undefined) {
		if (lstatSync(path, { throwIfNoEntry: false })) return { status: "warn", message: `${path} cannot be read (a broken link?). ${link}` };
		// The other rule file of the kit shows that the module agy is installed.
		return existsSync(join(rules, "tenant-kit.md")) ? { status: "warn", message: `${path} is missing. ${link}` }
			: { status: "info", message: "the module agy is not installed, so agy gets no rule block." };
	}
	// The same reading of the trigger as in the command /plain of agy.
	const trigger = /^---\r?\n([\s\S]*?)\r?\n---/.exec(text)?.[1].match(/^trigger:[ \t]*(["']?)([\w-]+)\1[ \t]*(?:#.*)?\r?$/m)?.[2];
	if (trigger === "manual") return { status: "info", message: `off (trigger: manual in ${path}).` };
	if (!text.includes(RULES_BLOCK)) return { status: "warn", message: `the text of ${path} differs from the rule block of the kit. Update the kit checkout that it links to, or remove your own file. ${link}` };
	if (trigger !== "always_on") return { status: "warn", message: `${path} has ${trigger ? `trigger: ${trigger}` : "no trigger"}, not always_on, so the rule block may not arrive.` };
	return { status: "ok", message: `on, current: ${path}.` };
}

/** One read-only row for each harness of the edition: is the plain language block installed, current and on? */
export function rulesChecks(options: RulesOptions): Check[] {
	const harnesses = options.harnesses ?? EDITION_HARNESSES;
	const rows: [Harness, string, (options: RulesOptions) => Row][] = [["pi", "Pi", piRow], ["claude", "Claude Code", claudeRow], ["agy", "agy", agyRow]];
	return rows.filter(([harness]) => hasHarness(harness, harnesses)).map(([harness, name, row]) => {
		let result: Row;
		try { result = row(options); }
		catch (error) { result = { status: "warn", message: `unknown: ${error instanceof Error ? error.message : String(error)}` }; }
		const { status, message } = result;
		return { id: `rules-${harness}`, status, message: `Plain language in ${name}: ${message}` };
	});
}
