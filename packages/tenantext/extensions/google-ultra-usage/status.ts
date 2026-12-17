import { readGoogleUsage } from "./reader.ts";
import { POLL_MS } from "./settings.ts";
import { fileSharedStore, type GoogleReading } from "./shared.ts";
import type { GoogleUsage } from "./usage.ts";

export const GOOGLE_REFRESH = "tenantext:google-ultra:refresh";
export const GOOGLE_STATUS = "tenantext:google-ultra:status";

export type GoogleStatus = { state: "absent" } | GoogleReading;

/** The local limit also works when the shared cache is unavailable. */
export function createGoogleStatus(loginPath: () => string | undefined, authorize: () => Promise<string | undefined>, emit: (status: GoogleStatus) => void) {
	const stop = new AbortController();
	let local: { path: string; status: GoogleReading } | undefined;
	let pending: Promise<GoogleUsage | undefined> | undefined;
	function refresh(command = false): Promise<GoogleUsage | undefined> {
		if (stop.signal.aborted) return Promise.resolve(undefined);
		const path = loginPath();
		if (!path) {
			local = undefined;
			emit({ state: "absent" });
			return Promise.resolve(undefined);
		}
		if (pending) return pending;
		const shared = fileSharedStore(path), now = Date.now();
		if (command) shared.write(now);
		else {
			let cached = shared.read(now);
			if (local?.path === path && local.status.checkedAt > (cached?.checkedAt ?? now - POLL_MS)
				&& local.status.checkedAt <= now) cached = local.status;
			if (cached || !shared.claim(now)) {
				emit(cached ? { ...cached } : { state: "unknown", checkedAt: now });
				return Promise.resolve(undefined);
			}
		}
		pending = readGoogleUsage(authorize, stop.signal).then(usage => {
			if (stop.signal.aborted) return;
			if (loginPath() !== path) {
				emit({ state: "absent" });
				return;
			}
			const checkedAt = Date.now();
			shared.write(checkedAt, usage);
			local = { path, status: usage
				? { state: "ok", checkedAt, remaining: usage.remaining, resetsAt: usage.resetsAt }
				: { state: "unknown", checkedAt } };
			emit({ ...local.status });
			return usage;
		}).finally(() => { pending = undefined; });
		return pending;
	}
	return { refresh, stop: () => stop.abort() };
}
