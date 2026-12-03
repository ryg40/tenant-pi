import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { runChecks } from "../extensions/doctor/checks.ts";
import type { CommandRunner } from "../extensions/doctor/herdr.ts";

const absent = Object.assign(new Error("spawn ENOENT"), { code: "ENOENT" });
const herdrRows = async (runCommand: CommandRunner) => {
	const dir = mkdtempSync(join(tmpdir(), "tenantext-doctor-herdr-"));
	try {
		const checks = await runChecks({ dir, cwd: dir, env: { HOME: dir }, which: async () => true, readCredential: () => undefined, runCommand });
		return checks.filter(c => c.id.startsWith("herdr"));
	} finally { rmSync(dir, { recursive: true, force: true }); }
};
const withStatus = (piLine: string): CommandRunner => async (command, args) => {
	if (command === "hc") throw absent;
	return args[0] === "--version" ? "herdr 0.9.5\n" : `${piLine}\nclaude: current (v11) (/x)\n`;
};

test("doctor: neither herdr nor hc on PATH gives one info row and no warn row", async () => {
	const rows = await herdrRows(async () => { throw absent; });
	assert.deepEqual(rows.map(r => [r.id, r.status]), [["herdr", "info"]]);
});

test("doctor: an outdated pi integration warns with the install command, a current one is ok", async () => {
	const outdated = (await herdrRows(withStatus("pi: outdated (v7 < v9) (/x)"))).find(r => r.id === "herdr-pi-integration");
	assert.equal(outdated?.status, "warn");
	assert.ok(outdated?.message.includes("herdr integration install pi"));
	assert.equal(outdated?.fix, undefined);
	const current = (await herdrRows(withStatus("pi: current (v9) (/x)"))).find(r => r.id === "herdr-pi-integration");
	assert.equal(current?.status, "ok");
});

test("doctor: a failed or timed-out herdr command gives an info row with unknown, and runChecks resolves", async () => {
	for (const error of [Object.assign(new Error("Command failed"), { code: 2 }), Object.assign(new Error("timed out"), { killed: true, signal: "SIGTERM" })]) {
		const rows = await herdrRows(async (command, args) => {
			if (command === "herdr" && args[0] === "--version") return "herdr 0.9.5\n";
			throw command === "hc" ? absent : error;
		});
		const row = rows.find(r => r.id === "herdr-pi-integration");
		assert.equal(row?.status, "info");
		assert.ok(row?.message.includes("unknown"));
	}
});
