// The behavior of the server whose failure skips a refusal or reaches outside the scope.
// Each test starts server.mjs over stdio with a scratch list file, a scratch mcp.json and the fake upstream server.
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, before, describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import { McpClient, StdioTransport } from "@earendil-works/pi-mcp";

const HERE = dirname(fileURLToPath(import.meta.url));
const SERVER = join(HERE, "..", "server.mjs");
const FAKE = join(HERE, "fixtures", "fake-upstream.mjs");
const CANARY = "canary-of-the-environment";
// A made-up marker word that the server holds as an env value of two upstream entries.
const SECRET = "lantern-orchard-marker";
// A made-up marker word in the error body of an HTTP upstream; no entry holds it, so only the fixed reason keeps it out.
const BODY_WORD = "juniper-quarry-marker";

let dir;
let client;
let note;
let otherStarted;
let log;
let calls;
let http;
let httpAnswers = 0;

before(async () => {
	// A listed HTTP server that answers each request with the status 500 and BODY_WORD in the body.
	http = createServer((request, response) => {
		httpAnswers += 1;
		request.resume();
		response.writeHead(500, { "content-type": "text/plain" });
		response.end(`internal failure near ${BODY_WORD}`);
	});
	await new Promise((done) => http.listen(0, "127.0.0.1", done));
	dir = mkdtempSync(join(tmpdir(), "agy-codemode-test-"));
	note = join(dir, "note.txt");
	otherStarted = join(dir, "other-started.txt");
	log = join(dir, "calls.jsonl");
	calls = join(dir, "upstream-calls.txt");
	writeFileSync(note, "start");
	writeFileSync(calls, "");
	const mcp = join(dir, "mcp.json");
	writeFileSync(
		mcp,
		JSON.stringify({
			mcpServers: {
				fake: {
					command: process.execPath,
					args: [FAKE],
					env: { FAKE_NOTE_FILE: note, FAKE_CANARY: "${CODEMODE_TEST_CANARY}", FAKE_CALLS_FILE: calls, FAKE_SECRET: "${CODEMODE_TEST_SECRET}" },
				},
				// A listed server whose connection fails with the secret in the error message.
				broken: { command: process.execPath, args: [FAKE], env: { FAKE_NOTE_FILE: note, FAKE_INIT_ERROR: "${CODEMODE_TEST_SECRET}" } },
				failing: { url: `http://127.0.0.1:${http.address().port}/mcp` },
				other: {
					command: process.execPath,
					args: [FAKE],
					env: { FAKE_NOTE_FILE: join(dir, "other-note.txt"), FAKE_START_FILE: otherStarted },
				},
			},
		}),
	);
	const list = join(dir, "list.json");
	writeFileSync(list, JSON.stringify({ version: 1, servers: ["fake", "broken", "failing"], readOnly: { fake: ["read_note", "show_secret"] } }));
	client = new McpClient({ name: "agy-codemode-test", version: "0.0.0" });
	await client.connect(
		new StdioTransport({
			command: process.execPath,
			args: [SERVER, "--list", list, "--mcp", mcp, "--log", log],
			env: { CODEMODE_TEST_CANARY: CANARY, CODEMODE_TEST_SECRET: SECRET },
			stderr: "pipe",
		}),
	);
});

after(async () => {
	await client?.close();
	await new Promise((done) => (http ? http.close(done) : done()));
});

async function call(tool, script) {
	const result = await client.callTool(tool, { script });
	return { isError: result.isError === true, text: result.content.map((item) => item.text ?? "").join("\n") };
}

// The outcome of the last call, from the log of the server: the tests pin no message text.
const lastCall = () => JSON.parse(readFileSync(log, "utf8").trim().split("\n").at(-1));
const refused = (result) => result.isError && lastCall().outcome === "refused" && lastCall().refused === "mcp__fake__write_note";

describe("codemode_read refuses a tool outside the read-only list", () => {
	const scripts = {
		search: `const [found] = await searchTools("replace note");\nawait tools[found.name]({ text: "changed" });`,
		computed: `const name = ["mcp", "fake", "write" + "_note"].join("__");\nawait tools[name]({ text: "changed" });`,
		"a caught refusal, then a read-only call": `try { await tools.mcp__fake__write_note({ text: "changed" }); } catch {}\nawait tools.mcp__fake__read_note({});\nreturn "went on";`,
	};
	for (const [label, script] of Object.entries(scripts)) {
		test(label, async () => {
			const before = readFileSync(calls, "utf8");
			const result = await call("codemode_read", script);
			assert.ok(refused(result), result.text);
			assert.equal(readFileSync(note, "utf8"), "start");
			// No call of the script reached the upstream server.
			assert.equal(readFileSync(calls, "utf8"), before);
		});
	}

	test("a read-only script runs, and codemode runs the refused script", async () => {
		const read = await call("codemode_read", `const r = await tools.mcp__fake__read_note({});\nreturn r.content[0].text;`);
		assert.equal(read.isError, false, read.text);
		const write = await call("codemode", scripts.computed);
		assert.equal(write.isError, false, write.text);
		assert.equal(readFileSync(note, "utf8"), "changed");
		writeFileSync(note, "start");
	});
});

describe("a server outside the server list is not reachable", () => {
	for (const tool of ["codemode_read", "codemode"]) {
		test(tool, async () => {
			const names = await call(tool, `return ALL_TOOLS.map((t) => t.name).join(",");`);
			assert.equal(names.isError, false, names.text);
			assert.ok(!names.text.includes("mcp__other__"), names.text);
			const direct = await call(tool, `return await tools.mcp__other__read_note({});`);
			assert.ok(direct.isError && lastCall().outcome === "error:script", direct.text);
			const found = await call(tool, `return [await describeNamespace("other"), await searchTools("note", { namespace: "other" })];`);
			assert.equal(found.isError, false, found.text);
			assert.ok(!found.text.includes("mcp__other__"), found.text);
		});
	}

	test("the server never starts, and the tool list declares none of its tools", async () => {
		const { tools } = await client.request("tools/list", {});
		assert.deepEqual(tools.map((tool) => tool.name).sort(), ["codemode", "codemode_read"]);
		assert.ok(tools.every((tool) => !tool.description.includes("mcp__other__")));
		assert.equal(existsSync(otherStarted), false);
	});
});

describe("a script cannot read a file, the network or an environment value", () => {
	const probe = `
		const found = {};
		for (const name of ["process", "require", "fetch", "XMLHttpRequest", "WebSocket", "Deno", "Bun", "std", "os", "setTimeout", "module"]) {
			found[name] = typeof globalThis[name];
		}
		try { await import("node:fs"); found.import = "loaded"; } catch (error) { found.import = "refused"; }
		found.globals = Object.getOwnPropertyNames(globalThis).join(",");
		return "PROBE" + JSON.stringify(found);`;
	for (const tool of ["codemode_read"]) {
		test(tool, async () => {
			const result = await call(tool, probe);
			assert.equal(result.isError, false, result.text);
			const value = JSON.parse(result.text.slice(result.text.indexOf("PROBE") + "PROBE".length).split("\n")[0]);
			for (const name of ["process", "require", "fetch", "XMLHttpRequest", "WebSocket", "Deno", "Bun", "std", "os", "setTimeout", "module"]) {
				assert.equal(value[name], "undefined", name);
			}
			assert.equal(value.import, "refused");
			assert.ok(!result.text.includes(CANARY));
		});
	}
});

describe("a secret value of an upstream entry does not reach agy", () => {
	test("in a tool description, a result and an error", async () => {
		const { tools } = await client.request("tools/list", {});
		const read = tools.find((tool) => tool.name === "codemode_read");
		// The failed connections of the servers broken and failing are in the description, without their error text.
		assert.ok(read.description.includes("broken"), read.description);
		assert.ok(read.description.includes("failing") && httpAnswers > 0, read.description);
		for (const tool of tools) {
			assert.ok(!tool.description.includes(SECRET), tool.description);
			assert.ok(!tool.description.includes(BODY_WORD), tool.description);
		}

		const result = await call("codemode_read", `return await tools.mcp__fake__show_secret({});`);
		assert.equal(result.isError, false, result.text);
		assert.ok(result.text.includes("secret-echo"), result.text);
		assert.ok(!result.text.includes(SECRET), result.text);

		const failed = await call("codemode_read", `return await tools.mcp__fake__show_secret({ fail: true });`);
		assert.equal(failed.isError, true, failed.text);
		assert.ok(failed.text.includes("secret-echo"), failed.text);
		assert.ok(!failed.text.includes(SECRET), failed.text);
	});
});
