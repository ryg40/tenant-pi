import { meterEnabled } from "../../shared/quota-meters.mjs";
import { AccountError, accountsRoot, freshReading, readingLifetimeMs, slotSources, type SlotSource } from "../../shared/claude-accounts.mjs";
import type { DetectOptions } from "./detect.ts";
import { fileSharedStore, sharedReadingPath, type SharedStore } from "./shared.ts";
import { ANTHROPIC_STATUS_EVENT, anthropicWindowTable, CACHED_READING_MS, createAnthropicStatus, type AnthropicAccountSnapshot, type AnthropicStatusOptions, type AnthropicStatusSnapshot } from "./status.ts";
import { homedir } from "node:os";

/**
 * The Anthropic meter with an optional account store (`claude-account`). With no store it is the one meter of
 * status.ts, unchanged. With a store it runs one meter per slot: the live slot reads the live Claude Code login, the
 * other slots read their slot folders. Each slot has its own shared reading and its own last good reading, so the
 * reading of one account never shows on the row of another. The meter never renews a token. A slot that is not live,
 * with an expired saved login, shows a fresh shared reading as `ok`, or the last good reading with the mark
 * `login expired` (the same `freshReading` rule as the status lines), never `error`. The owner renews
 * the login by starting the slot command (`claude1`, `claude2` or `claude3`) once.
 */
export interface AnthropicMeterOptions extends AnthropicStatusOptions {
	/** The slots and where each login lives now. Undefined: no store. */
	accounts?: () => SlotSource[] | undefined;
	/** The shared reading of one slot. */
	sharedFor?: (slot: string) => SharedStore;
}
type Meter = ReturnType<typeof createAnthropicStatus>;

/** Window labels that the footer shows (mirrors `ANTHROPIC_WINDOWS` in `ops-footer/adapters.ts`); `5h` never crosses to the footer. */
const FOOTER_WINDOWS = new Set(["7d", "opus", "sonnet", "fable"]);

export function createAnthropicMeter(options: AnthropicMeterOptions) {
	const clock = options.clock ?? Date.now;
	const env = () => options.detect().env ?? process.env, home = () => options.detect().home ?? homedir();
	const accounts = options.accounts ?? (() => slotSources(accountsRoot(env(), home()), env(), home()));
	// The shared reading of a slot carries the hash of its account id, so a reading of an earlier account of the slot is not used.
	const keys = new Map<string, string | undefined>();
	const sharedFor = options.sharedFor ?? ((slot: string) => fileSharedStore(sharedReadingPath(env(), home(), slot), () => keys.get(slot)));
	const single = createAnthropicStatus(options);
	const slots = new Map<string, SlotSource>();
	const meters = new Map<string, { meter: Meter; shared: SharedStore }>();
	let store = false, stopped = false;
	let combined: AnthropicStatusSnapshot = { checkedAt: 0, staleAfter: 300_000, state: "absent", windows: [] };
	// Keep only the expiry flag between Keychain polls. File logins can change between polls.
	const expired = new Set<string>();
	const slotDetect = (slot: string): DetectOptions => {
		const source = slots.get(slot)!;
		expired.delete(slot);
		return {
			...options.detect(), env: { ...env(), CLAUDE_CONFIG_DIR: source.active ? env().CLAUDE_CONFIG_DIR : source.configDir },
			onInactiveClaude() { if (!source.active) expired.add(slot); },
		};
	};
	const meterOf = (slot: string) => {
		let entry = meters.get(slot);
		if (!entry) {
			const shared = sharedFor(slot);
			entry = { shared, meter: createAnthropicStatus({ ...options, emit: () => {}, shared,
				settings: () => ({ ...options.settings(), sources: ["claude-code"] }), detect: () => slotDetect(slot),
				checkFileExpiry: () => {
					const source = slots.get(slot)!;
					return !source.active && !source.keychain;
				},
			}) };
			meters.set(slot, entry);
		}
		return entry;
	};
	/**
	 * A slot with no active token shows the remaining windows of its last shared reading as `unknown`, until no footer
	 * window is left or the reading is a day old. `expired`: the saved login of a slot that is not live, past its expiry.
	 * The row is then never `error`. The shared reading counts whatever the token: a fresh one shows as `ok`, an older one
	 * keeps the mark `login expired`, and with no usable reading the mark stands alone.
	 */
	const account = (source: SlotSource, snapshot: AnthropicStatusSnapshot, shared: SharedStore, now: number, pollMs: number): AnthropicAccountSnapshot => {
		const base = { slot: source.slot, active: source.active, ...(snapshot.plan ? { plan: snapshot.plan } : {}) };
		const current = (windows: AnthropicAccountSnapshot["windows"]) => windows.filter(w => !(w.resetsAt !== undefined && Date.parse(w.resetsAt) <= now));
		const footer = (windows: AnthropicAccountSnapshot["windows"]) => windows.some(w => FOOTER_WINDOWS.has(w.label));
		// The meter keeps its last `ok` snapshot between polls. After the expiry, a window past its reset does not count.
		const kept = expired.has(source.slot) && snapshot.state === "ok" ? current(snapshot.windows) : undefined;
		if (kept && footer(kept)) return { ...base, state: "ok", windows: kept, checkedAt: snapshot.checkedAt, staleAfter: snapshot.staleAfter };
		const late = expired.has(source.slot);
		if (snapshot.state !== "absent" && !late) return { ...base, state: snapshot.state, windows: snapshot.windows, checkedAt: snapshot.checkedAt, staleAfter: snapshot.staleAfter };
		const reading = shared.read();
		const windows = current(reading.windows);
		const usable = reading.at !== undefined && footer(windows) && now - reading.at < CACHED_READING_MS;
		const mark = late && !freshReading(usable ? reading.at : undefined, now, pollMs) ? { expired: true } : {};
		if (usable) return { ...base, state: late && !mark.expired ? "ok" : "unknown", windows, checkedAt: reading.at!, staleAfter: readingLifetimeMs(pollMs), saved: true, ...mark };
		return { ...base, state: late ? "unknown" : snapshot.state, windows: [], checkedAt: snapshot.checkedAt, staleAfter: snapshot.staleAfter, ...mark };
	};
	const publish = () => { if (!stopped) options.emit(ANTHROPIC_STATUS_EVENT, structuredClone(combined)); };
	const collect = async (force = false, minimumMs?: number): Promise<AnthropicStatusSnapshot> => {
		const settings = options.settings();
		let sources: SlotSource[] | undefined;
		try { sources = settings.mode !== "off" && settings.sources.includes("claude-code") ? accounts() : undefined; } catch (error) { if (error instanceof AccountError) throw error; sources = undefined; }
		store = Boolean(sources?.length);
		if (!sources?.length || stopped) return single.refresh(force, minimumMs);
		// Resolve the live slot before filtering. Hiding every slot must not start the unnumbered meter.
		const enabled = ({ slot }: { slot: string }) => meterEnabled("claude", slot, home());
		sources = sources.filter(enabled);
		for (const [slot, entry] of meters) {
			if (sources.some(source => source.slot === slot)) continue;
			entry.meter.stop();
			meters.delete(slot);
		}
		const pollMs = settings.pollSeconds * 1000;
		for (const source of sources) {
			// A switch moves the login, not the account's last poll attempt.
			if (keys.get(source.slot) !== source.accountKey) {
				meters.get(source.slot)?.meter.stop();
				meters.delete(source.slot);
			}
			if (source.active) expired.delete(source.slot);
			slots.set(source.slot, source);
			keys.set(source.slot, source.accountKey);
		}
		const collected = await Promise.all(sources.map(async source => {
			const { meter, shared } = meterOf(source.slot);
			return account(source, await meter.refresh(force, source.active ? minimumMs : undefined), shared, clock(), pollMs);
		}));
		if (stopped) return combined;
		const readings = collected.filter(enabled);
		const live = readings.find(a => a.active);
		const shown = readings.filter(a => a.windows.length || a.state === "error" || a.expired);
		// Expired rows carry their own mark and do not make the group stale; among the rest, the earliest deadline wins.
		const oldest = shown.filter(a => !a.expired && a.checkedAt > 0)
			.reduce<AnthropicAccountSnapshot | undefined>((o, a) => !o || a.checkedAt + a.staleAfter < o.checkedAt + o.staleAfter ? a : o, undefined);
		combined = {
			checkedAt: oldest?.checkedAt ?? (shown.length ? 0 : clock()),
			staleAfter: oldest?.staleAfter ?? (shown.length ? 0 : pollMs * 2),
			state: shown.length ? (shown.some(a => a.state === "error") ? "error" : shown.some(a => a.state === "ok") ? "ok" : "unknown") : "absent",
			...(live ? { source: "claude-code" as const, ...(live.plan ? { plan: live.plan } : {}) } : {}),
			windows: live?.windows ?? [], accounts: readings,
		};
		publish();
		return combined;
	};
	return {
		async refresh(force = false, minimumMs?: number) {
			try { return await collect(force, minimumMs); }
			catch (error) {
				if (!(error instanceof AccountError)) throw error;
				store = true;
				combined = { checkedAt: clock(), staleAfter: 300_000, state: "error", windows: [], error: error.message };
				publish();
				return combined;
			}
		},
		snapshot: () => store ? combined : single.snapshot(),
		stop() { stopped = true; single.stop(); for (const { meter } of meters.values()) meter.stop(); },
		report(): string {
			if (!store) return single.report();
			if (combined.error) return `## Anthropic usage\n\n- ${combined.error}`;
			const lines = ["## Anthropic usage", "", "- Account store: one row per slot. The active slot holds the live Claude Code login."];
			for (const a of combined.accounts ?? []) {
				const meter = meters.get(a.slot)?.meter;
				const snap = meter?.snapshot();
				// Keep non-conflicting meter bullets (Mode, Source, Reading, Waiting, Tried); drop the raw State line and table.
				const details = (meter?.report().split("\n").slice(2) ?? []).filter(line => line.startsWith("- ") && !line.startsWith("- State: "));
				const reason = snap && snap.state === a.state && !a.expired && snap.error ? ` (${snap.error})` : "";
				const knownReadingTime = a.saved === true && Number.isFinite(a.checkedAt) && a.checkedAt > 0;
				const reading = a.windows.length && (a.state === "unknown" || (a.state === "ok" && snap?.state !== "ok"))
					? knownReadingTime
						? ` ${a.state === "ok" ? "Shared reading" : "Last reading"} ${new Date(a.checkedAt).toISOString()}.`
						: " The windows are the last good reading."
					: "";
				lines.push("", `### Slot ${a.slot}${a.active ? " (active)" : ""}`, "", `- State: ${a.state}${reason}.${a.expired ? " Login expired." : ""}${reading}`,
					...details, ...anthropicWindowTable(a.windows));
			}
			return lines.join("\n");
		},
	};
}
