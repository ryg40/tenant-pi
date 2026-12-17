import { readFileSync } from "node:fs";
import { join } from "node:path";
import { agentDir } from "../../src/agent-dir.ts";

export const POLL_MS = 300_000;

export function googleUsageEnabled(dir = agentDir()): boolean {
	try {
		return JSON.parse(readFileSync(join(dir, "google-ultra-usage", "settings.json"), "utf8"))?.enabled !== false;
	} catch (error) {
		return (error as NodeJS.ErrnoException).code === "ENOENT";
	}
}
