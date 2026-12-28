import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { DEFAULT_POLL_SECONDS } from "../../shared/claude-accounts.mjs";
import { agentDir } from "../../src/agent-dir.ts";
import { SOURCE_ORDER, type AnthropicSourceId } from "./detect.ts";

/**
 * `auto` (default): show the meter only when an active local credential gets a reading from the usage endpoint.
 * `on`: also show an error chip when detection or the request fails. `off`: never probe.
 */
export type AnthropicMode = "auto" | "on" | "off";
export interface AnthropicUsageSettings { mode: AnthropicMode; sources: AnthropicSourceId[]; pollSeconds: number }
export const defaults: AnthropicUsageSettings = { mode: "auto", sources: [...SOURCE_ORDER], pollSeconds: DEFAULT_POLL_SECONDS };

export const anthropicSettingsPath = (dir = agentDir()): string => join(dir, "anthropic-usage", "settings.json");

/**
 * `order` is the source list of this kit edition (detect.ts). A saved list that names only a source that the edition
 * leaves out (`["claude-code"]` in the core) keeps its meaning: no source and mode off, so the meter reads no other
 * login until the user selects `pi`.
 */
export function parseAnthropicSettings(value: unknown, order: readonly AnthropicSourceId[] = SOURCE_ORDER): AnthropicUsageSettings {
	const out: AnthropicUsageSettings = { ...defaults, sources: [...order] };
	if (!value || typeof value !== "object") return out;
	const v = value as Record<string, unknown>;
	if (v.mode === "auto" || v.mode === "on" || v.mode === "off") out.mode = v.mode;
	if (Array.isArray(v.sources)) {
		const sources = order.filter(s => (v.sources as unknown[]).includes(s));
		if (sources.length) out.sources = sources;
		else if ((v.sources as unknown[]).includes("claude-code")) { out.sources = []; out.mode = "off"; }
	}
	if (typeof v.pollSeconds === "number" && Number.isFinite(v.pollSeconds)) out.pollSeconds = Math.max(60, Math.min(3600, Math.floor(v.pollSeconds)));
	return out;
}
export function loadAnthropicSettings(path = anthropicSettingsPath(), env: NodeJS.ProcessEnv = process.env): AnthropicUsageSettings {
	let settings: AnthropicUsageSettings;
	try { settings = parseAnthropicSettings(existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : {}); }
	catch { settings = parseAnthropicSettings({}); }
	const mode = env.TENANTEXT_ANTHROPIC_USAGE;
	if (mode === "auto" || mode === "on" || mode === "off") settings.mode = mode;
	return settings;
}
