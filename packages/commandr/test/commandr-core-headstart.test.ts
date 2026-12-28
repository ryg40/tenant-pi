// The command `headstart`, against a stand-in model.
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

// @ts-ignore: the module is plain JavaScript.
import { pass } from "../commandr-core/core.mjs";

// Invented records in the shape of the Herdr app writer. The second question has no recommended option.
const T0 = Date.parse("2026-12-19T10:00:00.000Z");
const hex = (n: number) => n.toString(16).padStart(32, "0");
function dialog(n: number) {
	return {
		v: 1, type: "request.open", id: `req_${hex(n)}`, session: `sess-${n}`, terminal: `t${n}`, kind: "question", agent: "claude",
		status: "pending", tool_call_id: `call_${n}`,
		questions: [
			{ question: "Pick a colour?", header: "Colour", multi_select: false,
				options: [{ label: "Red (Recommended)", description: "a" }, { label: "Blue", description: "b" }] },
			{ question: "Pick a size?", header: "Size", multi_select: false,
				options: [{ label: "Small", description: "a" }, { label: "Large", description: "b" }] },
		],
		created_at: new Date(T0).toISOString(), expires_at: new Date(T0 + 600_000).toISOString(),
	};
}

function world(t: TestContext) {
	const dir = mkdtempSync(join(tmpdir(), "commandr-core-test-"));
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	const input = join(dir, "in"), state = join(dir, "state");
	mkdirSync(input, { mode: 0o700 });
	const env: Record<string, string> = { COMMANDR_REQUESTS_ROOT: input, COMMANDR_STATE_ROOT: state, COMMANDR_MACHINE: "host1", HOME: dir };
	const runner = () => ({ status: 1, stdout: "", stderr: "", error: null }); // a stand-in `hc`: no pane is known
	return {
		state, env,
		write: (name: string, text: string) => writeFileSync(join(input, name), text, { mode: 0o600 }),
		pass: () => pass({ env, runner, now: () => T0 + 60_000 } as any),
	};
}

// The command `headstart` against a stand-in model. `reply` gives the status and the body of each reply.
async function headstartWorld(t: TestContext, reply: (body: any) => [number, string]) {
	const w = world(t), bodies: any[] = [];
	const server = createServer((req, res) => {
		let body = "";
		req.on("data", (c) => { body += c; }).on("end", () => {
			bodies.push(JSON.parse(body));
			const [code, text] = reply(bodies.at(-1));
			res.writeHead(code, { "content-type": "application/json" }).end(text);
		});
	});
	await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
	t.after(() => server.close());
	const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
	const cli = fileURLToPath(new URL("../commandr-core/cli.mjs", import.meta.url));
	return {
		...w, bodies,
		// It rejects when the command does not end with exit 0.
		run: (extra: Record<string, string> = { COMMANDR_HEADSTART_URL: url }) =>
			promisify(execFile)(process.execPath, [cli, "headstart"], { env: { ...w.env, GLIDE_API_KEY: "stand-in", ...extra } }),
		files: () => readdirSync(join(w.state, "questions")).map((n) => [n, readFileSync(join(w.state, "questions", n), "utf8")]),
		// An absent file and an empty file both mean: no answer recorded.
		lines: () => {
			const file = join(w.state, "headstart.jsonl");
			return existsSync(file) ? readFileSync(file, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : [];
		},
	};
}

test("headstart: a failed or malformed reply records nothing and changes no question; an answer changes no question", async (t) => {
	let reply: [number, string] = [500, "{}"];
	const w = await headstartWorld(t, () => reply);
	w.write(`req_${hex(31)}.json`, JSON.stringify(dialog(31)));
	w.pass();
	const before = w.files();
	const noul = (v: string): [number, string] => [200, `{"answers":{"q1":{"noul":${v}}}}`];
	for (reply of [[500, "{}"], [200, "no json"], [200, "null"], noul("1.2"), noul('"0.95"'), noul("null")] as [number, string][]) {
		await w.run();
		assert.deepEqual(w.lines(), [], JSON.stringify(reply));
	}
	reply = noul("0.95");
	const asked = w.bodies.length;
	await w.run();
	await w.run();
	assert.equal(w.bodies.length, asked + 1); // one request for one text
	assert.deepEqual(w.lines().map((l) => [l.score, l.headStart]), [[0.95, true]]);
	assert.equal(statSync(join(w.state, "headstart.jsonl")).mode & 0o777, 0o600);
	assert.deepEqual(w.files(), before);
});

test("headstart: with no address no request goes out", async (t) => {
	const w = await headstartWorld(t, () => [200, "{}"]);
	w.write(`req_${hex(32)}.json`, JSON.stringify(dialog(32)));
	w.pass();
	await w.run({});
	assert.equal(w.bodies.length, 0);
	assert.deepEqual(w.lines(), []);
});

test("headstart: a recommended option with a never-list action is no head start", async (t) => {
	const w = await headstartWorld(t, () => [200, '{"answers":{"q1":{"noul":0.99}}}']);
	const actions = ["Deploy the new build", "Push the branch to origin", "Store the api key", "Delete the old folder", "Buy more credits", "Slack the team the numbers", "Yes", "Run all tests locally"];
	actions.forEach((label, i) => {
		const d = dialog(40 + i);
		if (i > 5) d.questions[0].question = "Deploy the new build to production now?";
		d.questions[0].options[0].label = `${label} (Recommended)`;
		w.write(`${d.id}.json`, JSON.stringify(d));
	});
	w.pass();
	await w.run();
	assert.equal(w.lines().length, actions.length);
	// The last label has its own local action: the deploy in its question is no veto, and the model answers.
	const [local, ...vetoed] = w.lines().sort((a, b) => a.veto.length - b.veto.length);
	assert.deepEqual([local.veto, local.whole, local.score], [[], ["deploy"], 0.99]);
	assert.ok(vetoed.every((l) => l.veto.length > 0 && l.headStart === false && l.score === null));
});

test("headstart: a question that the model refuses does not stop an older question", async (t) => {
	const w = await headstartWorld(t, (body) => body.state.q1.question === "Newer?" ? [400, "{}"] : [200, '{"answers":{"q1":{"noul":0.95}}}']);
	for (const [n, question, age] of [[50, "Older?", 60_000], [51, "Newer?", 0]] as [number, string, number][]) {
		const d = dialog(n);
		d.questions[0].question = question;
		d.created_at = new Date(Date.parse(d.created_at) - age).toISOString();
		w.write(`${d.id}.json`, JSON.stringify(d));
	}
	w.pass();
	await w.run();
	assert.deepEqual(w.lines().map((l) => l.score), [0.95]);
});

test("headstart: a link in the place of its file changes no question file", async (t) => {
	const w = await headstartWorld(t, () => [200, '{"answers":{"q1":{"noul":0.95}}}']);
	w.write(`req_${hex(52)}.json`, JSON.stringify(dialog(52)));
	w.pass();
	const before = w.files();
	symlinkSync(join(w.state, "questions", before[0][0]), join(w.state, "headstart.jsonl"));
	await w.run().catch(() => {}); // the exit code is free here
	assert.deepEqual(w.files(), before);
});
