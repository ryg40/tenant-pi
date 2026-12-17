import { parseZonedTimestamp } from "../../src/period-end.ts";

export interface GoogleUsage {
	remaining: number;
	resetsAt: number;
	shares: { model: string; percent: number }[];
}

const percent = (n: unknown): n is number => typeof n === "number" && n >= 0 && n <= 100;

export function parseGoogleUsage(value: unknown, token: string): GoogleUsage | undefined {
	if (!value || typeof value !== "object") return;
	const { remainingPercentage: remaining, resetTime, modelUsages } = value as Record<string, unknown>;
	const resetsAt = parseZonedTimestamp(resetTime);
	if (!percent(remaining) || resetsAt === undefined) return;
	const shares: GoogleUsage["shares"] = [];
	for (const item of Array.isArray(modelUsages) ? modelUsages : []) {
		const model = item?.modelId;
		if (typeof model !== "string" || !/^[a-z0-9][a-z0-9._/-]{0,99}$/i.test(model) || model.includes(token)
			|| !percent(item.usedPercentage)) continue;
		shares.push({ model, percent: item.usedPercentage });
	}
	return { remaining, resetsAt, shares };
}

export function googleUsageReport(usage?: GoogleUsage): string {
	if (!usage) return "Google AI Ultra monthly allowance: unknown";
	const reset = new Date(usage.resetsAt).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "long" });
	return [
		`Google AI Ultra monthly allowance: ${usage.remaining.toFixed(1)}% left, ${(100 - usage.remaining).toFixed(1)}% used`,
		`Resets: ${reset}`,
		usage.shares.length ? "Share of usage by model:" : "No model breakdown available.",
		...usage.shares.map(s => `${s.model}: ${s.percent.toFixed(1)}%`),
	].join("\n");
}
