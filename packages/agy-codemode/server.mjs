#!/usr/bin/env node
// The codemode MCP server of the kit for agy (stdio). Two tools:
//   codemode_read  runs a script; the first call of a tool outside the read-only list is refused at run time.
//                  scripts/kit_agy.py writes the agy allow rule mcp(<server>/codemode_read) for it.
//   codemode       runs a script with each tool of the listed servers. No rule: agy asks the user each time.
//
// Usage: node server.mjs --list <list file> --mcp <profile>/mcp.json [--log <file>]
//   --list  the list file of the host: the servers that a script reaches and the read-only tools (lib/config.mjs)
//   --mcp   the mcp.json of the Pi profile: the entries of those servers, with their credentials
//   --log   optional: one JSON line per call, with the script; the folder must exist (the server makes no folder)
// A bad argument or file: one line on standard error, exit 2.
//
// Redaction: the server knows the secret values of the upstream entries (each resolved `env` and `headers` value,
// lib/values.mjs). Each free text to agy (the text of a result, the message of an error, a tool description), each
// line on standard error and each log line loses each such value; a value shorter than MIN_SECRET_CHARS stays, and so
// does a value that is part of a tool name of this server (TOOL_NAMES: a public word). The protocol fields stay as
// they are: ids, method names, tool names, schemas and the other fixed fields (lib/mcp-server.mjs). A failed
// connection gives the model only the server name and a short fixed reason (lib/upstreams.mjs). The normal result of
// a listed tool is its contract: the server changes nothing else in it.
import { appendFileSync, statSync } from "node:fs";
import { dirname } from "node:path";
import { ConfigError, loadList, loadServers } from "./lib/config.mjs";
import { serveStdio } from "./lib/mcp-server.mjs";
import { runScript } from "./lib/run.mjs";
import { toolList } from "./lib/tools.mjs";
import { STDIO_KILL_AFTER_MS, Upstreams } from "./lib/upstreams.mjs";
import { Secrets } from "./lib/values.mjs";

const INFO = { name: "tenant-kit-agy-codemode", version: "0.1.0" };
const TOOL_NAMES = ["codemode_read", "codemode"];
// tools/list waits this long for the upstream servers, so that the description can declare their tools.
const LIST_WAIT_MS = 10_000;
// At shutdown the server exits at the latest this long after the kill step of a stdio upstream.
const EXIT_MARGIN_MS = 1000;

function fail(text) {
	process.stderr.write(`agy-codemode: ${text}\n`);
	process.exit(2);
}

function options(argv) {
	const known = new Set(["--list", "--mcp", "--log"]);
	const found = {};
	for (let index = 0; index < argv.length; index += 2) {
		const flag = argv[index];
		if (!known.has(flag)) fail(`unknown argument ${JSON.stringify(flag)}; usage: server.mjs --list <file> --mcp <file> [--log <file>]`);
		const value = argv[index + 1];
		if (!value || value.startsWith("--")) fail(`${flag} needs a file path`);
		found[flag.slice(2)] = value;
	}
	if (!found.list || !found.mcp) fail("--list and --mcp are required");
	return found;
}

const args = options(process.argv.slice(2));
const secrets = new Secrets({ keep: TOOL_NAMES });
let upstreams;
try {
	const list = loadList(args.list);
	const { servers, problems } = loadServers(args.mcp, list);
	for (const server of list.readOnly.keys()) {
		if (!list.servers.includes(server)) process.stderr.write(`agy-codemode: readOnly names ${server}, which is not in servers; it has no effect\n`);
	}
	upstreams = new Upstreams(servers, list.readOnly, { problems, secrets });
} catch (error) {
	if (error instanceof ConfigError) fail(error.message);
	throw error;
}
// The folder of the log must exist: a recursive mkdir under /proc loops for ever in Node 22.22.2 (a probe of 2026-11-28).
if (args.log && !statSync(dirname(args.log), { throwIfNoEntry: false })?.isDirectory()) {
	fail(`the folder of the log ${args.log} does not exist`);
}

function log(event) {
	if (!args.log) return;
	try {
		appendFileSync(args.log, `${JSON.stringify(secrets.redactDeep({ time: new Date().toISOString(), ...event }))}\n`, { mode: 0o600 });
	} catch (error) {
		process.stderr.write(`agy-codemode: cannot write the log ${args.log}: ${error.message}\n`);
	}
}

// Connect at start, so that the first tools/list finds the servers ready.
upstreams.tools().catch(() => {});

// Close each upstream at once, also one that still connects, and exit when each has closed. A stdio upstream that
// ignores the end of its stdin and SIGTERM gets SIGKILL after STDIO_KILL_AFTER_MS; the last exit comes after it.
let closing;
function shutdown() {
	closing ??= (async () => {
		setTimeout(() => process.exit(0), STDIO_KILL_AFTER_MS + EXIT_MARGIN_MS).unref();
		await upstreams.close().catch(() => {});
		process.exit(0);
	})();
	return closing;
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

serveStdio({
	info: INFO,
	onEnd: shutdown,
	redact: (text) => secrets.redact(text),
	listTools: async () => {
		const { entries, problems } = await upstreams.tools({ waitMs: LIST_WAIT_MS });
		return toolList(entries, problems);
	},
	callTool: async (name, toolArgs, { signal }) => {
		if (!TOOL_NAMES.includes(name)) {
			return { isError: true, content: [{ type: "text", text: `agy-codemode: unknown tool ${name}` }] };
		}
		try {
			const run = await runScript(name, toolArgs?.script, upstreams, { signal, secrets });
			log({ mode: name, outcome: run.outcome, refused: run.refused, calls: run.calls, script: toolArgs?.script });
			return run.result;
		} catch (error) {
			log({ mode: name, outcome: "server-error", error: String(error), script: toolArgs?.script });
			return { isError: true, content: [{ type: "text", text: `${name}: server error: ${error.message ?? error}` }] };
		}
	},
});
log({ event: "start", list: args.list, mcp: args.mcp });
