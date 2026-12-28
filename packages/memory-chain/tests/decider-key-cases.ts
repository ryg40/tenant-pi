// Run the same key-file contract against both clients, at the request boundary.
import assert from "node:assert/strict";
import fs from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { TestContext } from "node:test";

export async function checkDeciderKeys(
	t: TestContext,
	send: (env: NodeJS.ProcessEnv, apiKey?: string) => Promise<string | undefined>,
) {
	const home = fs.mkdtempSync(join(tmpdir(), "decider-"));
	t.after(() => fs.rmSync(home, { recursive: true, force: true }));
	const env = { HOME: home, XDG_CONFIG_HOME: "relative", DECISION_API_KEY: "env-marker" };
	const warnings: string[] = [];
	t.mock.method(console, "warn", (...args: unknown[]) => warnings.push(args.join(" ")));
	async function check(label: string, expected: string | undefined, apiKey?: string, rejected = false) {
		const header = await send(env, apiKey);
		assert.ok(header === (expected ? `Bearer ${expected}` : undefined), label);
		assert.equal(warnings.length, rejected ? 1 : 0, label);
		if (rejected) {
			const warning = warnings.pop()!;
			assert.ok(warning.length > 0 && warning.length < 100 && !/marker|[\r\n]/.test(warning), label);
		}
	}
	const fallback = (label: string) => check(label, "env-marker", undefined, true);
	await check("missing file", "env-marker");
	const defaults = join(home, ".config", "owner-popup");
	fs.mkdirSync(defaults, { recursive: true, mode: 0o700 });
	fs.writeFileSync(join(defaults, "decider.key"), "default-marker", { mode: 0o600 });
	await check("relative XDG falls back to HOME", "default-marker");

	env.XDG_CONFIG_HOME = join(home, "xdg");
	const dir = join(env.XDG_CONFIG_HOME, "owner-popup");
	fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
	const file = join(dir, "decider.key");
	const write = (text: string) => fs.writeFileSync(file, text, { mode: 0o600 });
	write("  file-marker \t\r\n");
	await check("explicit key", "option-marker", "option-marker");
	await check("empty override disables lookup", undefined, "");
	await check("trimmed file beats stale environment", "file-marker");
	fs.writeFileSync(file + ".next", "next-marker\n", { mode: 0o600 });
	fs.renameSync(file + ".next", file);
	await check("rotation without restart", "next-marker");
	write("x".repeat(4096));
	await check("exact size limit", "x".repeat(4096));
	write("file-marker");

	fs.chmodSync(file, 0o640);
	await fallback("group access");
	await check("unchanged invalid file skips repeat warning", "env-marker");
	fs.chmodSync(file, 0o601);
	await fallback("other access");
	fs.chmodSync(file, 0o600);
	const otherUid = fs.statSync(file).uid + 1;
	const fstat = fs.fstatSync;
	function mockOwner(match: (stat: fs.Stats | fs.BigIntStats) => boolean) {
		return t.mock.method(fs, "fstatSync", (...args: Parameters<typeof fstat>) => {
			const stat = fstat(...args);
			if (!match(stat)) return stat;
			return Object.assign(stat, { uid: typeof stat.uid === "bigint" ? BigInt(otherUid) : otherUid });
		});
	}
	const foreignFile = mockOwner((stat) => stat.isFile());
	await fallback("wrong file owner");
	foreignFile.mock.restore();
	t.mock.method(fs, "readSync", () => 0, { times: 1 });
	await fallback("short read");
	t.mock.method(fs, "readSync", () => { throw new Error("read-marker"); }, { times: 1 });
	await fallback("read error");
	for (const bad of [
		"", "  \n", "file-marker\nnext-marker", "file-marker\n\n", "file-marker\rnext-marker",
		"file-marker\u2028", "file-marker\0", "x".repeat(4097),
	]) {
		write(bad);
		await fallback("invalid line or size");
	}
	fs.unlinkSync(file);
	fs.mkdirSync(file);
	await fallback("not a file");
	fs.rmdirSync(file);

	fs.symlinkSync(join(defaults, "decider.key"), file);
	await fallback("symbolic link");
	fs.unlinkSync(file);
	write("file-marker");
	await check("valid file resets warning suppression", "file-marker");
	fs.chmodSync(dir, 0o720);
	await fallback("writable folder");
	fs.chmodSync(dir, 0o700);
	// Alter only directory fstat ownership so the file stays owned by the current user.
	const foreignFolder = mockOwner((stat) => stat.isDirectory());
	await fallback("wrong folder owner");
	foreignFolder.mock.restore();

	// Swap in a folder with the same owner and mode, then a link. Both files pass the file checks.
	const open = fs.openSync;
	for (const linked of [false, true]) {
		const swap = t.mock.method(fs, "openSync", (...args: Parameters<typeof open>) => {
			if (String(args[0]).endsWith("/decider.key")) {
				fs.renameSync(dir, dir + "-real");
				if (linked) fs.symlinkSync(defaults, dir);
				else fs.renameSync(defaults, dir);
			}
			return open(...args);
		});
		await fallback(linked ? "folder linked during open" : "folder replaced during open");
		swap.mock.restore();
		if (linked) {
			await fallback("linked folder");
			fs.unlinkSync(dir);
		} else {
			fs.renameSync(dir, defaults);
		}
		fs.renameSync(dir + "-real", dir);
	}
}
