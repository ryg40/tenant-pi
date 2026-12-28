import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync, constants, existsSync, fstatSync, openSync, readFileSync, realpathSync, statSync } from "node:fs";
import { join } from "node:path";
import { codexMeterEnabled, withUserDir, writePrivateJson } from "./quota-meters.mjs";

// Only the default profile owns the unqualified status-line cache: tenant-pi, tenant-pi-full (an older install)
// or main (the name of INSTALL.md), the first that is a folder. Each reader of the cache uses this order.
export function codexCache(profile, home) {
	const profiles = join(home, ".pi", "profiles");
	const preferred = ["tenant-pi", "tenant-pi-full", "main"].map(name => join(profiles, name))
		.find(dir => statSync(dir, { throwIfNoEntry: false })?.isDirectory());
	const real = realpathSync(profile);
	const isDefault = preferred !== undefined && real === realpathSync(preferred);
	const key = createHash("sha256").update(real).digest("hex").slice(0, 8);
	return { key, isDefault, name: isDefault ? "codex-usage" : `codex-usage-${key}` };
}

export const CACHED_LIMITS_MS = 24 * 60 * 60 * 1000;
const providerId = /^openai-codex(?:-[1-9]\d*)?$/;
const plans = new Set(["free", "go", "plus", "pro", "pro_lite", "team", "business", "enterprise", "edu", "unknown"]);
const time = value => Number.isSafeInteger(value) && value > 0 ? value : undefined;
const iso = value => typeof value === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)$/.test(value)
	&& Number.isFinite(Date.parse(value)) ? new Date(value).toISOString() : undefined;

// Project both new and old rows. Never copy arbitrary cache keys, labels, routing or collector data.
function publicRow(row) {
	const provider = row?.provider;
	if (typeof provider !== "string" || !providerId.test(provider)) return;
	const label = provider === "openai-codex" ? "Codex 1" : `Codex ${provider.split("-").at(-1)}`;
	if (row.login === false) return { provider, label, state: "unknown", login: false, windows: [] };
	if (!["ok", "error", "unknown"].includes(row.state) || !Array.isArray(row.windows)) return;
	const windows = [];
	for (const w of row.windows.slice(0, 8)) {
		if (!Number.isFinite(w?.remainingPercent) || w.remainingPercent < 0 || w.remainingPercent > 100) return;
		const resetsAt = iso(w.resetsAt);
		if (w.resetsAt !== undefined && !resetsAt) return;
		windows.push({ label: typeof w.label === "string" && /^(?:[1-9]\d{0,2}[mhd]|week|weekly|daily)$/i.test(w.label) ? w.label : "window",
			remainingPercent: w.remainingPercent, resetsAt, unavailable: w.unavailable === true || undefined });
	}
	const result = { provider, label, state: row.state, windows: row.state === "error" ? [] : windows };
	if (plans.has(row.plan)) result.plan = row.plan;
	const s = row.subscription;
	if (s?.source === "token-file" && ["cached", "stale", "past", "unavailable"].includes(s.state)) {
		result.subscription = { source: "token-file", state: s.state, collectedAt: iso(s.collectedAt),
			periodEndsAt: iso(s.periodEndsAt), providerCheckedAt: iso(s.providerCheckedAt) };
	}
	return result;
}

function valid(row, at, now) {
	return at !== undefined && at <= now && now - at < CACHED_LIMITS_MS && row.windows.some(w => !w.unavailable)
		&& row.windows.every(w => w.resetsAt === undefined || Date.parse(w.resetsAt) > now);
}

// The footer has one clock for the group. Only visible cached percentages can lower it.
// The rail uses the individual goodAt values on unknown rows instead.
export function visibleCodexReading(snapshot, goodAt, now) {
	let checkedAt = snapshot.checkedAt;
	const accounts = snapshot.accounts.filter(row => {
		if (row.state !== "unknown" || !Array.isArray(row.windows) || !row.windows.some(w => w && !w.unavailable)) return true;
		const at = time(goodAt?.[row.provider]);
		if (!row.windows.every(Boolean) || !valid(row, at, now)) return false;
		if (row.windows.some(w => !w.unavailable && !/^5h$/i.test(w.label))) checkedAt = Math.min(checkedAt, at);
		return true;
	});
	return { ...snapshot, checkedAt, accounts };
}

function safe(info) {
	return info.isFile() && info.nlink === 1 && info.uid === process.geteuid() && !(info.mode & 0o077) && info.size <= 65536;
}

function previousReading(path, cache, observing = false) {
	let fd;
	try { fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK); }
	catch (error) { if (error.code === "ENOENT") return {}; throw error; }
	try {
		if (!safe(fstatSync(fd))) return;
		const data = JSON.parse(readFileSync(fd, "utf8"));
		if (data?.profileKey === cache.key) return data;
		if (cache.isDefault && data?.profileKey === undefined && data?.snapshot) return data;
		return observing ? undefined : {};
	} catch (error) { if (error instanceof SyntaxError) return observing ? undefined : {}; throw error; }
	finally { closeSync(fd); }
}

function cacheDir(create, task) {
	const home = process.env.HOME, root = process.env.XDG_CACHE_HOME || join(home, ".cache");
	const standard = root === join(home, ".cache");
	return withUserDir(standard ? home : root, standard ? [".cache", "claude-pi-footer"] : ["claude-pi-footer"], create, task);
}

// flock on the inherited open description lasts until the parent closes it, even on a crash.
// All three writers take this short directory lock for read/merge/rename only, never for a poll.
function update(cache, change, publishing = false, observing = false) {
	try {
		return cacheDir(true, dir => {
			const fd = openSync(dir, constants.O_RDONLY | constants.O_DIRECTORY);
			try {
				// A completed collection can wait out a burst of writers. Keep the shorter render and claim budget.
				const waitMs = publishing ? 150 : 50;
				const options = { stdio: ["ignore", "ignore", "ignore", fd], timeout: waitMs + 50, killSignal: "SIGKILL" };
				// No failed start: on macOS, its short-lived child can still hold the lock.
				const lock = existsSync("/usr/bin/flock") ? spawnSync("/usr/bin/flock", ["-w", String(waitMs / 1000), "3"], options)
					: spawnSync("python3", ["-IS", "-c", "import fcntl; fcntl.flock(3, fcntl.LOCK_EX)"], { ...options, timeout: 1000 });
				if (lock.status !== 0) return;
				const path = join(dir, cache.name + ".json");
				const previous = previousReading(path, cache, observing);
				if (!previous) return;
				const now = Date.now(), old = history(previous, now, cache.key);
				old.profileKey = previous.profileKey === undefined && previous.snapshot ? undefined : cache.key;
				const next = change(old, now, previous);
				if (!next || next === old) return next;
				writePrivateJson(path, next);
				return next;
			} finally { closeSync(fd); }
		});
	} catch { /* The shared cache is optional. */ }
}

// A snapshot without starts predates per-provider ordering. Use its collection start as the default.
// A hidden provider can have no sample yet. Its explicit zero lets an earlier first result still arrive.
function history(old, now, key) {
	const checkedAt = time(old.snapshot?.checkedAt);
	// A legacy file can carry verified ordering without giving its readings a profile.
	const scoped = old.profileKey === key;
	const ordered = scoped || old.orderKey === key;
	const startedAt = ordered && Number.isFinite(old.startedAt) ? old.startedAt : scoped ? checkedAt ?? 0 : 0;
	const starts = Object.fromEntries(Object.entries(ordered ? old.starts ?? {} : {}).filter(([id, at]) =>
		providerId.test(id) && Number.isFinite(at) && at >= 0 && at <= startedAt));
	const pending = Object.fromEntries(Object.entries(ordered ? old.pending ?? {} : {}).filter(([id, at]) =>
		providerId.test(id) && Number.isFinite(at) && at > 0 && now - at < CACHED_LIMITS_MS));
	const reading = { startedAt, starts, pending, attemptAt: time(old.attemptAt), goodAt: {} };
	if (!scoped && old.snapshot) reading.orderKey = key;
	if (!checkedAt || !Array.isArray(old.snapshot.accounts)) return reading;
	const accounts = [];
	for (const raw of old.snapshot.accounts) {
		const row = publicRow(raw);
		if (!row) continue;
		const at = time(old.goodAt?.[row.provider] ?? (row.state === "ok" ? checkedAt : undefined));
		if (valid(row, at, now) && now - checkedAt < CACHED_LIMITS_MS) reading.goodAt[row.provider] = at;
		else if (row.windows.some(w => !w.unavailable)) continue;
		accounts.push(row);
	}
	return { ...reading, at: checkedAt, snapshot: { checkedAt, staleAfter: time(old.snapshot.staleAfter), accounts } };
}

// Mark actual requests, not renders. Only the newest pending start per provider
// matters. An older logout can clear a row but must not erase this newer start.
function begin(old, providers, startedAt) {
	let changed = false;
	for (const id of providers) {
		if (providerId.test(id) && startedAt > Math.max(old.starts[id] ?? old.startedAt, old.pending[id] ?? 0)) {
			old.pending[id] = startedAt;
			changed = true;
		}
	}
	return changed ? { ...old } : old;
}

// A claim is not a sample. In particular, never assign an untagged Claude reading to this profile.
function reserve(cache, pollMs, providers, startedAt) {
	return update(cache, (old, now) => {
		const since = now - (old.attemptAt ?? -Infinity);
		if (since >= 0 && since < pollMs) return;
		return { ...begin(old, providers, startedAt), attemptAt: now };
	});
}

// The latest complete scope covers removals. Only providers skipped by that collection need an
// earlier start. Thus a late disjoint result can win without a growing list of removed providers.
function save(cache, snapshot, { startedAt, hidden, credentialErrors, removed = [] }) {
	return update(cache, (old, now, stored) => {
		if (!Number.isFinite(startedAt) || (snapshot && (!time(snapshot.checkedAt) || !time(snapshot.staleAfter)))) return;
		const incoming = new Map();
		for (const raw of snapshot?.accounts ?? []) {
			const row = publicRow(raw);
			if (row) incoming.set(row.provider, row);
		}
		const skipped = new Set(hidden.filter(id => providerId.test(id)));
		const priorStart = id => old.starts[id] ?? old.startedAt;
		// Only a winning scoped success can replace unverified history. Until then remove
		// definite logouts, but leave unrelated legacy readings untagged and out of Pi.
		const legacy = !old.profileKey;
		const promote = legacy && [...incoming.values()].some(row => row.state === "ok" && startedAt > priorStart(row.provider));
		const reconcile = !snapshot || (legacy && !promote);
		if (reconcile) {
			for (const row of incoming.values()) {
				if (row.login !== false) skipped.add(row.provider);
			}
			incoming.clear();
			if (!needsRemoval(stored, skipped, removed, cache)) return old;
		} else if (legacy) {
			old = { startedAt: old.startedAt, starts: old.starts, pending: old.pending, goodAt: {}, attemptAt: old.attemptAt };
		}
		const sample = reconcile ? old.snapshot : snapshot;
		const checkedAt = Math.max(old.at ?? 0, sample?.checkedAt ?? 0);
		const latest = Math.max(old.startedAt, startedAt);
		const accounts = [], goodAt = {}, starts = {};
		const previous = new Map((old.snapshot?.accounts ?? []).map(row => [row.provider, row]));
		let changed = startedAt > old.startedAt;
		for (const id of new Set([...incoming.keys(), ...skipped, ...previous.keys(), ...Object.keys(old.starts)])) {
			const prior = priorStart(id);
			const wins = !skipped.has(id) && startedAt > prior;
			const start = wins ? startedAt : prior;
			if (start < latest) starts[id] = start;
			if (wins) changed = true;
			const current = incoming.get(id);
			let row = wins ? current : previous.get(id);
			let at = wins ? (row?.state === "ok" ? sample.checkedAt : undefined) : old.goodAt[id];
			if (wins && current && credentialErrors.includes(id) && current.login !== false) {
				// A local fallback must not resurrect a reading cleared by another session.
				at = old.goodAt[id];
				row = at ? { ...previous.get(id), state: "unknown", subscription: current.subscription }
					: { provider: id, label: current.label, state: "error", windows: [], subscription: current.subscription };
			} else if (!reconcile && skipped.has(id) && startedAt > prior) {
				if (!at) continue;
				row = { ...row, state: "unknown", subscription: undefined };
			}
			if (!row) continue;
			if (at) {
				goodAt[id] = at;
				if (at < checkedAt) row = { ...row, state: "unknown" };
			}
			accounts.push(row);
		}
		// Return the winner to Pi without touching its file or advancing the poll floor.
		if (!changed) return old;
		const attemptAt = reconcile ? old.attemptAt : Math.max(checkedAt, old.attemptAt <= now ? old.attemptAt : 0);
		const pending = Object.fromEntries(Object.entries(old.pending).filter(([id, at]) => at > startedAt || skipped.has(id)));
		const next = { startedAt: latest, starts, pending, attemptAt, goodAt };
		if (reconcile && legacy) next.orderKey = cache.key;
		else next.profileKey = cache.key;
		// A cold logout is an ordering barrier, not a sample or a poll attempt.
		if (sample) {
			next.at = checkedAt;
			next.snapshot = { checkedAt, staleAfter: sample.staleAfter, accounts };
		}
		return next;
	}, Boolean(snapshot), !snapshot);
}

// A missing file or a valid empty login is definite. Other read failures are not evidence of logout.
export function codexSource(account, profile, tokenFileNoLogin) {
	try {
		if (account.tokenFile) {
			if (!statSync(account.tokenFile).isFile()) return;
			return !tokenFileNoLogin?.(account.tokenFile);
		}
		const auth = JSON.parse(readFileSync(join(profile, "auth.json"), "utf8").replace(/^\uFEFF/, ""));
		if (auth && typeof auth === "object" && !Array.isArray(auth)) return Object.hasOwn(auth, account.provider);
	} catch (error) { if (error.code === "ENOENT") return false; }
}

function needsRemoval(stored, keep, removed, cache) {
	if (stored === undefined) return false;
	if (removed.length && (!(stored.startedAt > 0) || (stored.profileKey !== cache.key && stored.orderKey !== cache.key))) return true;
	return (Array.isArray(stored.snapshot?.accounts) && stored.snapshot.accounts.some(row => row && row.login !== false && !keep.has(row.provider)))
		|| [stored.starts, stored.pending].some(map => Object.keys(map ?? {}).some(id => providerId.test(id) && !keep.has(id)));
}

function observe(cache) {
	try { return cacheDir(false, dir => previousReading(join(dir, cache.name + ".json"), cache, true)); }
	catch (error) { if (error.code === "ENOENT") return {}; }
}

// Reconcile a confirmed absence even before the first sample. Check again under lock.
export function codexSources(settings, profile, tokenFileNoLogin, cache, writable) {
	const startedAt = performance.timeOrigin + performance.now();
	const present = [], keep = [], held = [], removed = [];
	for (const account of settings.accounts) {
		const source = codexMeterEnabled(account.provider) ? codexSource(account, profile, tokenFileNoLogin) : undefined;
		if (source) present.push(account);
		if (source === undefined) held.push(account.provider);
		if (source !== false) keep.push(account.provider);
		else removed.push(account.provider);
	}
	let stored = observe(cache);
	if (writable && needsRemoval(stored, new Set(keep), removed, cache)) {
		save(cache, undefined, { startedAt, hidden: keep, credentialErrors: [], removed });
	}
	// Both status lines respect a legacy poll claim, but cannot verify the scope of its quota.
	if (stored?.profileKey !== cache.key) stored = { attemptAt: time(stored?.attemptAt) };
	return { present, held, stored, startedAt };
}

// Only an ordinary Pi collection, never a routing update or throttled replay. No new fetch or timer.
export function sharePiReading(profile, snapshot, collection) {
	const home = process.env.HOME;
	if (!home || (process.env.XDG_CACHE_HOME && process.env.XDG_CACHE_HOME !== join(home, ".cache"))) return;
	try {
		const cache = codexCache(profile, home);
		if (!cache.isDefault) return;
		if (!snapshot) {
			update(cache, old => begin(old, collection.polling, collection.startedAt), false, true);
			return;
		}
		const reading = save(cache, snapshot, collection);
		if (!reading) return;
		if (reading.profileKey && reading.snapshot) return reading;
		// A winning removal can have no scoped snapshot. Do not replay a defeated success.
		const accounts = snapshot.accounts.filter(row => !row.windows.length ||
			collection.startedAt > (reading.starts[row.provider] ?? reading.startedAt));
		if (accounts.length !== snapshot.accounts.length) return { snapshot: { ...snapshot, accounts }, goodAt: {} };
	} catch { /* The cache is optional. */ }
}

// Both status lines use the extension's collector. Older package overrides can lack CREDENTIAL_ERRORS.
export async function refreshCodexReading(cache, settings, pollMs, loadStatus, sources) {
	const candidates = sources?.present ?? settings.accounts;
	const enabled = candidates.filter(a => codexMeterEnabled(a.provider));
	const startedAt = sources?.startedAt ?? performance.timeOrigin + performance.now();
	if (!enabled.length || !reserve(cache, pollMs, enabled.map(a => a.provider), startedAt)) return;
	const { createCodexStatus, collectLimitsFor, CODEX_STATUS_EVENT, CREDENTIAL_ERRORS, NO_LOGIN_ERROR } = await loadStatus();
	let snapshot;
	const pi = { events: { emit: (event, value) => { if (event === CODEX_STATUS_EVENT) snapshot = value; }, on: () => () => {} }, on: () => {} };
	// The event and refresh result both omit rows hidden while the collector was running.
	const collect = collectLimitsFor(settings.explicit === true);
	const loggedOut = new Set(), missing = new Set();
	let checked = enabled;
	const status = createCodexStatus(pi, enabled, async (accounts, signal) => {
		checked = accounts;
		const results = await collect(accounts, signal);
		// Only the accounts passed to the collector were checked. It omits missing
		// files, but returns a credential error for a transient read failure.
		for (const account of accounts) {
			const result = results.find(r => r.account.provider === account.provider)?.result;
			if (!result) missing.add(account.provider);
			else if (!result.success && NO_LOGIN_ERROR && result.error === NO_LOGIN_ERROR) loggedOut.add(account.provider);
		}
		return results;
	});
	const results = await status.refresh({});
	if (!snapshot?.checkedAt) return;
	const hidden = candidates.filter(a => !checked.includes(a) || !codexMeterEnabled(a.provider)).map(a => a.provider);
	const credentialErrors = results.filter(r => !r.result.success && CREDENTIAL_ERRORS?.has(r.result.error)).map(r => r.account.provider);
	const accounts = snapshot.accounts.filter(a => !hidden.includes(a.provider) && !loggedOut.has(a.provider));
	for (const provider of loggedOut) accounts.push({ provider, login: false });
	const held = hidden.filter(id => !loggedOut.has(id) && !missing.has(id));
	save(cache, { ...snapshot, accounts }, { startedAt, hidden: [...held, ...(sources?.held ?? [])],
		credentialErrors, removed: [...loggedOut, ...missing] });
}
