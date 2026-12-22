import { existsSync } from "node:fs";
import { join } from "node:path";
import { KIT_HERDR_SCRIPTS } from "./herdr-skill.ts";

/** A harness of a kit edition: Pi, Claude Code (`claude`) or the Antigravity CLI (`agy`). */
export type Harness = "pi" | "claude" | "agy";

/**
 * The harnesses of this kit edition, the same rule as `EDITION_HARNESSES` of the herdr skill (`scripts/_common.py`):
 * pi, claude when `skills/herdr/scripts/harness_claude.py` is present, agy when `harness_agy.py` is present. The core
 * edition leaves out both files (`scripts/editions/core.txt`). There the extensions start no `claude` and no `agy`,
 * read no Claude Code login and offer neither harness.
 */
export function editionHarnesses(scripts = KIT_HERDR_SCRIPTS): readonly Harness[] {
	return (["pi", "claude", "agy"] as const).filter(harness => harness === "pi" || existsSync(join(scripts, `harness_${harness}.py`)));
}

export const EDITION_HARNESSES: readonly Harness[] = editionHarnesses();

/** True when this kit edition has the harness. */
export const hasHarness = (harness: Harness, harnesses: readonly Harness[] = EDITION_HARNESSES): boolean => harnesses.includes(harness);
