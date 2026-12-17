import { readStoredCredential, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { hasGoogleLogin, PROVIDER } from "./detect.ts";
import { googleUsageEnabled } from "./settings.ts";
import { sharedReadingPath } from "./shared.ts";
import { createGoogleStatus, GOOGLE_REFRESH, GOOGLE_STATUS } from "./status.ts";
import { googleUsageReport } from "./usage.ts";

export default function googleUltraUsage(pi: ExtensionAPI) {
	const loginPath = () => {
		const credential = readStoredCredential(PROVIDER);
		return hasGoogleLogin(credential) ? sharedReadingPath(credential) : undefined;
	};
	if (!googleUsageEnabled() || !loginPath()) return;
	let registry: ExtensionContext["modelRegistry"] | undefined;
	const meter = createGoogleStatus(loginPath, async () => {
		// Pi resolves the OAuth header and owns the refresh lock. Never forward any other provider headers.
		const result = await registry?.getProviderAuth(PROVIDER);
		if (result?.source !== "OAuth") return;
		return result.auth.headers?.Authorization ?? undefined;
	}, status => pi.events.emit(GOOGLE_STATUS, status));

	// The footer can start before this extension. Only poll when it asks, not in headless sessions.
	let requested = false;
	const unsubscribe = pi.events.on(GOOGLE_REFRESH, () => {
		if (registry) void meter.refresh();
		else requested = true;
	});
	pi.on("session_start", (_event, ctx) => {
		registry = ctx.modelRegistry;
		if (requested) void meter.refresh();
	});
	pi.on("session_shutdown", () => { registry = undefined; unsubscribe(); meter.stop(); });
	pi.registerCommand("usage", {
		description: "Show the Google AI Ultra monthly allowance and each model's share of usage",
		handler: async (_args, ctx) => {
			const usage = await meter.refresh(true);
			if (registry) ctx.ui.notify(googleUsageReport(usage), "info");
		},
	});
}
