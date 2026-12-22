import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { macosComputerUseChecks } from "../extensions/doctor/computer-use.ts";

// The fixture follows the kit pin, so a pin move does not break the test.
const spec: string = JSON.parse(readFileSync(new URL("../../../config/manifest.json", import.meta.url), "utf8")).components["computer-use-macos"].source.spec;
const version = spec.split("@").at(-1);

function profile(desktop?: Record<string, unknown>): string {
	const dir = mkdtempSync(join(tmpdir(), "doctor-cu-macos-"));
	writeFileSync(join(dir, "settings.json"), JSON.stringify({ packages: [`npm:${spec}`] }));
	mkdirSync(join(dir, "extensions"));
	writeFileSync(join(dir, "extensions", "pi-computer-use.json"), JSON.stringify(desktop ?? {}));
	const root = join(dir, "npm", "node_modules", "@injaneity", "pi-computer-use");
	mkdirSync(root, { recursive: true });
	writeFileSync(join(root, "package.json"), JSON.stringify({ version }));
	// A placeholder at the configured helper path. The doctor must not start it.
	const bin = join(dir, "pi-computer-use.app", "Contents", "MacOS");
	mkdirSync(bin, { recursive: true });
	writeFileSync(join(bin, "bridge"), "");
	chmodSync(join(bin, "bridge"), 0o755);
	return dir;
}

const status = (checks: { id: string; status: string }[]) => Object.fromEntries(checks.map(c => [c.id, c.status]));

test("macOS doctor checks stay off other platforms and warn when the safe defaults change", () => {
	assert.deepEqual(status(macosComputerUseChecks({ dir: profile(), env: {}, platform: "linux" })), { "computer-use-macos": "warn" });
	const dir = profile({ computer_use: { browser_use: false, headless: true } });
	const env = { PI_COMPUTER_USE_HELPER_APP_PATH: join(dir, "pi-computer-use.app"), PI_COMPUTER_USE_BROWSER_USE: "", PI_COMPUTER_USE_HEADLESS: "" };
	const safe = status(macosComputerUseChecks({ dir, cwd: dir, env, platform: "darwin" }));
	assert.equal(safe["computer-use-macos-version"], "ok");
	assert.equal(safe["computer-use-macos-helper"], "ok");
	assert.equal(safe["computer-use-macos-settings"], "ok");
	assert.equal(status(macosComputerUseChecks({ dir, env: { ...env, PI_CU_SOCKET_PATH: "" }, platform: "darwin" }))["computer-use-macos-helper"], "warn");
	const full = status(macosComputerUseChecks({ dir: profile({ browser_use: true, headless: false }), cwd: dir, env, platform: "darwin" }));
	assert.equal(full["computer-use-macos-settings"], "warn");
});
