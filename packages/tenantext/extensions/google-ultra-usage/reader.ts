import { parseGoogleUsage, type GoogleUsage } from "./usage.ts";

const ENDPOINT = "https://generativelanguage.googleapis.com/v1alpha:getUsagePerUserQuota";

/** Bound the wait for Pi too. Pi may still need to finish a locked refresh after we stop waiting. */
export async function readGoogleUsage(authorize: () => Promise<string | undefined>, stopped: AbortSignal,
	fetcher: typeof fetch = fetch): Promise<GoogleUsage | undefined> {
	const signal = AbortSignal.any([stopped, AbortSignal.timeout(10_000)]);
	try {
		signal.throwIfAborted();
		const header = await Promise.race([
			authorize(),
			new Promise<undefined>(resolve => signal.addEventListener("abort", () => resolve(undefined), { once: true })),
		]);
		if (!header || !/^Bearer \S+$/.test(header) || signal.aborted) return;
		const response = await fetcher(ENDPOINT, { headers: { Authorization: header }, redirect: "error", signal });
		if (response.status !== 200) {
			void response.body?.cancel().catch(() => {});
			return;
		}
		const usage = parseGoogleUsage(await response.json(), header.slice("Bearer ".length));
		if (!signal.aborted && usage && usage.resetsAt > Date.now()) return usage;
	} catch { /* Do not expose auth, transport or JSON errors. */ }
	return undefined;
}
