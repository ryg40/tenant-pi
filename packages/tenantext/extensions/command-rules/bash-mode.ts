import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { HARNESS_TOOLS, refusal, scriptRule, scriptsDir } from "../../claude-code/scripts/bash-mode-rules.mjs";

/** The custom entry of the session that keeps the switch, so a reload or a resume of the session keeps it. */
export const ENTRY_TYPE = "bash-mode";
/** The system prompt section that carries the script rule while bash-mode is on. */
export const PROMPT_SECTION = "bash-mode";

interface BashModeState {
	on: boolean;
	/** The active tools just before /bash-mode on; off restores them. */
	before?: string[];
}

/**
 * /bash-mode [status|on|off]. On takes the built-in tools edit, write, grep, find and ls out of the active set and
 * refuses a read of a file that is not an image. Off restores the active set of before on. bash, the extension tools
 * and the MCP tools stay. The switch applies to this session only.
 * While the switch is on, each run gets the script rule as one section of the system prompt. Pi builds the prompt
 * options again for each run, so the section goes away after off.
 */
export function registerBashMode(pi: ExtensionAPI): void {
	const removed = HARNESS_TOOLS.pi.removed;
	let state: BashModeState = { on: false };

	const without = (names: string[]) => names.filter((name) => !removed.includes(name));
	const say = (ctx: ExtensionContext, text: string) => (ctx.hasUI ? ctx.ui.notify(text, "info") : console.error(text));
	const describe = () => state.on
		? `bash-mode on: ${removed.join(", ")} off; read reads images only. bash, extension and MCP tools stay. Reusable Python scripts: ${scriptsDir()}`
		: "bash-mode off: all tools as before.";

	function restore(ctx: ExtensionContext) {
		let saved: BashModeState | undefined;
		for (const entry of ctx.sessionManager.getBranch()) {
			if (entry.type === "custom" && entry.customType === ENTRY_TYPE) saved = entry.data as BashModeState;
		}
		const was = state;
		state = saved?.on ? { on: true, before: saved.before } : { on: false };
		if (state.on) pi.setActiveTools(without(pi.getActiveTools()));
		else if (was.on) pi.setActiveTools([...new Set([...(was.before ?? []), ...pi.getActiveTools()])]);
	}

	pi.registerCommand("bash-mode", {
		description: "bash-mode for this session: status, on, off. On leaves bash and image reads.",
		handler: async (args, ctx) => {
			const word = String(args ?? "").trim().split(/\s+/)[0] || "status";
			if (word === "on" && !state.on) {
				const before = pi.getActiveTools();
				pi.setActiveTools(without(before));
				state = { on: true, before };
				pi.appendEntry<BashModeState>(ENTRY_TYPE, state);
			} else if (word === "off" && state.on) {
				pi.setActiveTools([...new Set([...(state.before ?? []), ...pi.getActiveTools()])]);
				state = { on: false };
				pi.appendEntry<BashModeState>(ENTRY_TYPE, state);
			} else if (!["on", "off", "status"].includes(word)) {
				say(ctx, "Usage: /bash-mode [status|on|off]");
				return;
			}
			say(ctx, describe());
		},
	});

	pi.on("tool_call", async (event) => {
		if (!state.on) return;
		const reason = refusal("pi", event.toolName, event.input);
		return reason ? { block: true, reason } : undefined;
	});
	pi.on("before_agent_start", async (event) => {
		// A Pi without prompt sections keeps the tool rules and gets no script rule.
		const sections = event.systemPromptOptions?.sections;
		if (state.on && sections) sections[PROMPT_SECTION] = scriptRule();
	});
	pi.on("session_start", async (_event, ctx) => restore(ctx));
	pi.on("session_tree", async (_event, ctx) => restore(ctx));
}
