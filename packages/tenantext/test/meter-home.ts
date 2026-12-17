import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { TestContext } from "node:test";

/** Codex status reads the user's meter settings even when the test supplies the collector. */
export function meterHome(t: TestContext) {
	const home = mkdtempSync(join(realpathSync(tmpdir()), "meter-"));
	const old = { HOME: process.env.HOME, XDG_CACHE_HOME: process.env.XDG_CACHE_HOME };
	t.after(() => {
		for (const [key, value] of Object.entries(old)) {
			if (value === undefined) delete process.env[key]; else process.env[key] = value;
		}
		rmSync(home, { recursive: true, force: true });
	});
	process.env.HOME = home;
	delete process.env.XDG_CACHE_HOME;
	return home;
}
