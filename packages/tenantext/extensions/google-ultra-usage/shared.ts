import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, rmSync, rmdirSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { agentDir } from "../../src/agent-dir.ts";
import { POLL_MS } from "./settings.ts";
import type { GoogleUsage } from "./usage.ts";

export type GoogleReading =
	| { state: "unknown"; checkedAt: number }
	| { state: "ok"; checkedAt: number; remaining: number; resetsAt: number };

const sharedCacheDir = () => {
	const root = process.env.XDG_CACHE_HOME;
	return join(root && isAbsolute(root) ? root : join(homedir(), ".cache"), "claude-pi-footer");
};

/** Pi creates a new public key at login and keeps it across token refreshes. Never hash the private key or token. */
export function sharedReadingPath(credential: unknown): string {
	const key = (credential as { dpopKey?: { x?: unknown; y?: unknown } })?.dpopKey;
	const identity = typeof key?.x === "string" && typeof key.y === "string" ? JSON.stringify([key.x, key.y]) : resolve(agentDir());
	const login = createHash("sha256").update(identity).digest("hex").slice(0, 24);
	return join(sharedCacheDir(), `google-ultra-${login}.json`);
}

export function fileSharedStore(path: string) {
	function read(now: number): GoogleReading | undefined {
		try {
			// Only the footer reads the file. Never forward strings or extra fields from disk.
			const { checkedAt, remaining, resetsAt } = JSON.parse(readFileSync(path, "utf8"));
			if (!Number.isSafeInteger(checkedAt) || checkedAt <= 0 || checkedAt > now || now - checkedAt >= POLL_MS) return;
			if (typeof remaining !== "number" || remaining < 0 || remaining > 100 || !Number.isSafeInteger(resetsAt) || resetsAt <= now)
				return { state: "unknown", checkedAt };
			return { state: "ok", checkedAt, remaining, resetsAt };
		} catch { return undefined; }
	}

	function write(checkedAt: number, usage?: GoogleUsage) {
		const temporary = `${path}.${randomUUID()}.tmp`;
		try {
			mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
			const value = usage ? { checkedAt, remaining: usage.remaining, resetsAt: usage.resetsAt, shares: usage.shares } : { checkedAt };
			writeFileSync(temporary, JSON.stringify(value), { flag: "wx", mode: 0o600 });
			renameSync(temporary, path);
		} catch {
			try { rmSync(temporary, { force: true }); } catch { /* The cache is optional. */ }
		}
	}

	/** Serialize the check and claim, not the network call. A timestamp alone counts as an attempt, even after a crash. */
	function claim(now: number): boolean {
		const lock = `${path}.lock`;
		try {
			mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
			const prior = statSync(lock, { throwIfNoEntry: false });
			if (prior?.isDirectory() && now - prior.mtimeMs >= POLL_MS) rmdirSync(lock);
		} catch { return true; } // No usable cache. Keep the per-session limit.
		try { mkdirSync(lock, { mode: 0o700 }); }
		catch (error) { return (error as NodeJS.ErrnoException).code !== "EEXIST"; }
		try {
			if (read(Date.now())) return false;
			write(now);
			return true;
		} finally {
			try { rmdirSync(lock); } catch { /* A later poll can recover an abandoned lock. */ }
		}
	}
	return { read, claim, write };
}
