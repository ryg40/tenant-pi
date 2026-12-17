import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { readGoogleUsage } from "../extensions/google-ultra-usage/reader.ts";
import { fileSharedStore } from "../extensions/google-ultra-usage/shared.ts";
import { googleUsageReport } from "../extensions/google-ultra-usage/usage.ts";
import { googleStatus } from "../extensions/ops-footer/adapters.ts";
import { plainPaint } from "../extensions/ops-footer/paint.ts";
import { quotaRows } from "../extensions/ops-footer/render.ts";
import { quotaView } from "../extensions/ops-footer/view.ts";

const reply = {
	remainingPercentage: 99.9,
	resetTime: new Date(Date.now() + 86_400_000).toISOString(),
	modelUsages: [{ modelId: "gemini-4-neon", usedPercentage: 100 }],
};
const signal = new AbortController().signal;
const marker = randomUUID();
const authorize = async () => `Bearer ${marker}`;

test("an incomplete, refused or timed-out Google reading is unknown, not an empty allowance", async t => {
	const check = async (fetcher: typeof fetch) => {
		const usage = await readGoogleUsage(authorize, signal, fetcher);
		assert.equal(usage, undefined);
		assert.match(googleUsageReport(usage), /unknown/);
		assert.doesNotMatch(googleUsageReport(usage), /0%/);
	};
	for (const fields of [
		{ remainingPercentage: undefined }, { remainingPercentage: 101 },
		{ resetTime: undefined }, { resetTime: "invalid" },
	]) await check(async () => Response.json({ ...reply, ...fields }));
	await check(async () => Response.json(reply, { status: 403 }));
	const controller = new AbortController();
	t.mock.method(AbortSignal, "timeout", () => controller.signal);
	await check(async (_url, options) => {
		controller.abort(new DOMException("timeout", "TimeoutError"));
		options?.signal?.throwIfAborted();
		return Response.json(reply);
	});
});

test("Google auth errors, echoed tokens and extra response fields stay out of reports, the cache and footer lines", async t => {
	const dir = mkdtempSync(join(tmpdir(), "google-ultra-usage-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	const path = join(dir, "usage.json");
	const leak = `Authorization: ${await authorize()}`;
	const reject = async (): Promise<never> => { throw new Error(leak); };
	const readings = [
		await readGoogleUsage(reject, signal),
		await readGoogleUsage(authorize, signal, reject),
		await readGoogleUsage(authorize, signal, async () => new Response(leak, { status: 401 })),
		await readGoogleUsage(authorize, signal, async () => Response.json({
			...reply, modelUsages: [{ modelId: `gemini-${marker}`, usedPercentage: 100 }],
		})),
		await readGoogleUsage(authorize, signal, async () => Response.json({ ...reply, debug: leak })),
	];
	assert.equal(readings.at(-1)?.remaining, 99.9);
	for (const reading of readings) {
		const now = Date.now();
		const status = googleStatus({ state: reading ? "ok" : "unknown", checkedAt: now, ...reading, error: leak }, now);
		assert.ok(status);
		const rows = quotaRows(quotaView(status, now), 120, plainPaint, () => false, now);
		assert.ok(rows.length);
		fileSharedStore(path).write(now, reading);
		for (const text of [readFileSync(path, "utf8"), JSON.stringify(status), googleUsageReport(reading), ...rows.map(row => row.text)]) {
			assert.doesNotMatch(text, /authorization|bearer/i);
			assert.ok(!text.includes(marker));
		}
	}
});
