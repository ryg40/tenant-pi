// The MCP server of the Claude Code plugin: one tool `memory_find` over the on-demand search.
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { handle, PROTOCOL_VERSIONS, TOOL } from "../scripts/mcp-server.mjs";
import { runSearch } from "../src/ondemand.mjs";

const request = (id, method, params) => ({ jsonrpc: "2.0", id, method, params });

test("mcp: the server names its one tool in the instructions, and a call returns the block of the search", async () => {
	const start = await handle(request(1, "initialize", { protocolVersion: "1999-01-01" }));
	assert.ok(PROTOCOL_VERSIONS.includes(start.result.protocolVersion));
	assert.match(start.result.instructions, /memory_find/);
	assert.equal(await handle({ jsonrpc: "2.0", method: "notifications/initialized" }), null);
	const list = await handle(request(2, "tools/list"));
	assert.deepEqual(list.result.tools.map((tool) => tool.name), [TOOL.name]);

	const store = { name: "fake-store", search: async () => ({ hits: [{ source: "fake:1", title: "Alpha", text: "MARKTEXT alpha build steps", score: 1 }] }) };
	const seen = [];
	const search = (input) => { seen.push(input.query); return runSearch({ ...input, stores: [store], decider: { baseUrl: "http://127.0.0.1:9" }, env: { HOME: "/nonexistent-home" } }); };
	const call = await handle(request(3, "tools/call", { name: TOOL.name, arguments: { query: " alpha build " } }), { search });
	assert.deepEqual(seen, ["alpha build"]);
	assert.equal(call.result.isError, false);
	assert.match(call.result.content[0].text, /MARKTEXT/);

	const down = { name: "down-store", search: async () => ({ status: "omitted", reason: "not available" }) };
	const none = await handle(request(4, "tools/call", { name: TOOL.name, arguments: { query: "alpha" } }), { search: (input) => runSearch({ ...input, stores: [down], decider: { baseUrl: "http://127.0.0.1:9" }, env: { HOME: "/nonexistent-home" } }) });
	assert.match(none.result.content[0].text, /\nNext: (?!.*holds no answer).+$/);
});

test("mcp: an empty query, another tool name, a search that throws and an unknown method give fixed texts", async () => {
	const empty = await handle(request(1, "tools/call", { name: TOOL.name, arguments: { query: " " } }));
	assert.equal(empty.result.isError, true);
	assert.match(empty.result.content[0].text, /memory_find/);
	assert.match(empty.result.content[0].text, /query/);
	const other = await handle(request(2, "tools/call", { name: "other", arguments: {} }));
	assert.equal(other.result.isError, true);
	const broken = await handle(request(3, "tools/call", { name: TOOL.name, arguments: { query: "SECRETWORD" } }), { search: async () => { throw new Error("SECRETWORD"); } });
	assert.equal(broken.result.isError, true);
	assert.equal(JSON.stringify(broken).includes("SECRETWORD"), false);
	assert.equal((await handle(request(4, "nope"))).error.code, -32601);
});

test("mcp: the server process answers through a symlinked folder with a space in its path, and exits 0 when stdin closes", { timeout: 10000 }, async (t) => {
	const root = mkdtempSync(join(tmpdir(), "memory mcp "));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const link = join(root, "linked package");
	symlinkSync(fileURLToPath(new URL("..", import.meta.url)), link);
	const child = spawn(process.execPath, [join(link, "scripts", "mcp-server.mjs")], { stdio: ["pipe", "pipe", "pipe"] });
	t.after(() => child.kill());
	let out = "";
	child.stdout.on("data", (chunk) => { out += chunk; });
	const code = new Promise((resolve) => child.on("close", resolve));
	const lines = [request(1, "initialize", { protocolVersion: PROTOCOL_VERSIONS[1] }), { jsonrpc: "2.0", method: "notifications/initialized" }, request(2, "tools/list")];
	child.stdin.end(`${lines.map((line) => JSON.stringify(line)).join("\n")}\nnot json\n`);
	assert.equal(await code, 0);
	// A parse error is answered at once.
	const replies = new Map(out.trim().split("\n").map((line) => JSON.parse(line)).map((reply) => [reply.id, reply]));
	assert.deepEqual([...replies.keys()].sort(), [1, 2, null]);
	assert.equal(replies.get(1).result.protocolVersion, PROTOCOL_VERSIONS[1]);
	assert.deepEqual(replies.get(2).result.tools.map((tool) => tool.name), [TOOL.name]);
	assert.equal(replies.get(null).error.code, -32700);
});
