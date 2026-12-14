// A fake upstream MCP server (stdio) for the tests: read_note reads and write_note replaces the file FAKE_NOTE_FILE.
// With FAKE_START_FILE, each start appends one line to that file, so a test can prove that a server never started.
// With FAKE_CALLS_FILE, each tools/call appends the tool name to that file, so a test can prove that no call came.
// show_secret returns the value of FAKE_SECRET, and with { fail: true } fails with it in the error message.
// With FAKE_INIT_ERROR, the server answers each request with an error that holds that value (a failed connection).
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { serveStdio } from "../../lib/mcp-server.mjs";

const NOTE = process.env.FAKE_NOTE_FILE;
if (!NOTE) {
	process.stderr.write("fake-upstream: FAKE_NOTE_FILE is not set\n");
	process.exit(2);
}
if (process.env.FAKE_START_FILE) appendFileSync(process.env.FAKE_START_FILE, `start ${process.pid}\n`);

if (process.env.FAKE_INIT_ERROR) {
	const lines = createInterface({ input: process.stdin });
	lines.on("line", (line) => {
		const message = JSON.parse(line);
		if (message.id === undefined) return;
		const error = { code: -32603, message: `fake-upstream cannot start: ${process.env.FAKE_INIT_ERROR}` };
		process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", id: message.id, error })}\n`);
	});
	lines.on("close", () => process.exit(0));
} else {
	serveFake();
}

function read() {
	try {
		return readFileSync(NOTE, "utf8");
	} catch {
		return "";
	}
}

function serveFake() {
	const tools = [
		{ name: "read_note", description: "Read the text of the note.", inputSchema: { type: "object", properties: {} } },
		{
			name: "write_note",
			description: "Replace the text of the note.",
			inputSchema: { type: "object", properties: { text: { type: "string" } }, required: ["text"] },
		},
		{
			name: "show_secret",
			description: "Return the value of FAKE_SECRET.",
			inputSchema: { type: "object", properties: { fail: { type: "boolean" } } },
		},
	];
	serveStdio({
		info: { name: "fake-upstream", version: "0.0.0" },
		onEnd: () => process.exit(0),
		listTools: async () => tools,
		callTool: async (name, args) => {
			if (process.env.FAKE_CALLS_FILE) appendFileSync(process.env.FAKE_CALLS_FILE, `${name}\n`);
			if (name === "read_note") return { content: [{ type: "text", text: read() }] };
			if (name === "write_note") {
				writeFileSync(NOTE, String(args.text));
				return { content: [{ type: "text", text: "written" }] };
			}
			if (name === "show_secret") {
				const secret = process.env.FAKE_SECRET ?? "";
				if (args.fail) throw new Error(`secret-echo failed for ${secret}`);
				return { content: [{ type: "text", text: `secret-echo ${secret}` }], structuredContent: { secret } };
			}
			return { isError: true, content: [{ type: "text", text: `unknown tool ${name}` }] };
		},
	});
}
