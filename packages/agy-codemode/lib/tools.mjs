// The two tools of the server and their descriptions. agy loads MCP tools lazily: its prompt lists the two names, and
// the model reads a description from ~/.gemini/antigravity-cli/mcp/<server>/<tool>.json when it uses the tool. So
// the description of codemode_read holds the declarations of the upstream tools (name, arguments, read-only mark),
// and the model needs no discovery code in the script.
import { declaration } from "./run.mjs";

const DECLARATIONS_MAX_CHARS = 24_000;
const SUMMARY_MAX_CHARS = 400;

const SCRIPT_RULES = [
	"The script is raw JavaScript (no code fence), run as the body of an async function in a QuickJS sandbox: top-level await and return work. The script has no file system, network, timers, process or environment; it can only call the MCP tools below.",
	"- Call a tool as `await tools.mcp__<server>__<tool>({ ...args })`. It resolves to the CallToolResult of the server (`content`, `structuredContent`, `isError`), also for a tool error; read the text with `r.content.map((c) => c.text).join(\"\\n\")`.",
	"- `text(value)`, `console.log(...)` and `return value` give the output. `image(block)` forwards an image block.",
	"- `ALL_TOOLS`, `await searchTools(query)`, `await describeTool(name)` and `await describeNamespace(server)` find tools; codemode_read refuses none of them.",
	'- A first line `// @options: {"timeout_ms": 60000, "max_output_tokens": 2000}` sets the deadline (default 120000 ms) and the size of the result (default 10000 tokens; a longer result keeps its start and end).',
].join("\n");

const RESULT_TYPE =
	"type CallToolResult = { content: Array<{ type: string; text?: string; data?: string; mimeType?: string; [key: string]: unknown }>; structuredContent?: unknown; isError?: boolean };";

function summary(text) {
	const first = text.split(/\n\s*\n/, 1)[0].replace(/\s+/g, " ").trim();
	return first.length > SUMMARY_MAX_CHARS ? `${first.slice(0, SUMMARY_MAX_CHARS - 1)}…` : first;
}

/** The declarations of the upstream tools, grouped by server, within DECLARATIONS_MAX_CHARS. */
export function declarations(entries, problems) {
	const lines = [];
	let used = 0;
	const left = [];
	let server;
	for (const entry of entries) {
		const block = [];
		if (entry.server !== server) {
			server = entry.server;
			block.push(`  // Server ${server}${entry.serverDescription ? `: ${summary(entry.serverDescription)}` : ""}`);
		}
		block.push(`  /** ${summary(entry.description).replace(/\*\//g, "* /")} */`);
		block.push(`  ${declaration(entry, 2000).replace(/\n/g, "\n  ")} // ${entry.readOnly ? "read-only: runs in codemode_read" : "not read-only: codemode only"}`);
		const text = block.join("\n");
		if (used + text.length > DECLARATIONS_MAX_CHARS) {
			left.push(entry.name);
			continue;
		}
		used += text.length;
		lines.push(text);
	}
	const parts = ["The tools of the servers:", "```ts", "declare const tools: {", ...lines, "};", RESULT_TYPE, "```"];
	if (left.length > 0) parts.push(`More tools (describeTool(name) gives the declaration): ${left.join(", ")}`);
	if (entries.length === 0) parts.push("No server is connected now.");
	for (const problem of problems) parts.push(problem);
	return parts.join("\n");
}

const SCRIPT_SCHEMA = {
	type: "object",
	properties: { script: { type: "string", description: "The JavaScript of the script." } },
	required: ["script"],
	additionalProperties: false,
};

/** The tools/list result of the server. */
export function toolList(entries, problems) {
	return [
		{
			name: "codemode_read",
			description: [
				"Run a script that calls only read-only MCP tools. Use this tool first; it runs with no question to the user. The server refuses the first call of a tool that is not read-only, and the script stops there. After a refusal, call codemode with the same script.",
				SCRIPT_RULES,
				declarations(entries, problems),
			].join("\n"),
			inputSchema: SCRIPT_SCHEMA,
			annotations: { title: "Codemode (read-only tools)", readOnlyHint: true, openWorldHint: true },
		},
		{
			name: "codemode",
			description:
				"Run a script that can call each MCP tool of the servers, also tools that change data. The user approves each call. The script rules and the declarations of the tools are in the description of codemode_read: read it first. For a script that only reads, use codemode_read.",
			inputSchema: SCRIPT_SCHEMA,
			annotations: { title: "Codemode (all tools)", readOnlyHint: false, destructiveHint: true, openWorldHint: true },
		},
	];
}
