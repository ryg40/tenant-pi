// One script run in the QuickJS sandbox of @earendil-works/pi-codemode. The script reaches only the tools of the
// upstream servers of the list: no file system, network, timers, process or environment.
//
// mode "codemode_read": the first call of a tool that is not on the read-only list is refused at run time. The tool
// does not run, the script stops there (also when it catches the error), and the result is the refusal text.
// mode "codemode": each tool runs.
import { CodemodeSandbox, CodemodeSourceError, parseCodemodeSource, renderToolSignature } from "@earendil-works/pi-codemode";

const DEFAULT_TIMEOUT_MS = 120_000;
// As in Pi: `max_output_tokens` (default 10000) limits the text of the result, at about 4 characters per token.
const DEFAULT_MAX_OUTPUT_TOKENS = 10_000;
const CHARS_PER_TOKEN = 4;
const MEMORY_LIMIT_BYTES = 256 * 1024 * 1024;

/** The result of an MCP tool as a script gets it, as in Pi: the CallToolResult without `_meta`; an error resolves. */
function scriptResult(result) {
	const { _meta: _ignored, ...rest } = result;
	return rest;
}

export function refusalText(entry, ranBefore) {
	const lines = [
		`codemode_read refused the call tools.${entry.name}: that tool is not on the read-only list. The tool did not run, and the script stopped at that call.`,
	];
	if (ranBefore.length > 0) lines.push(`Read-only calls that ran before the stop: ${ranBefore.join(", ")}.`);
	lines.push("To run this script, call the tool codemode with the same script, unchanged. The user approves that call.");
	return lines.join("\n");
}

/** The declaration of one upstream tool, with the result type CallToolResult that the tool descriptions declare. */
export function declaration(entry, inputMaxChars = 4000) {
	return renderToolSignature({ name: entry.name, inputSchema: entry.inputSchema }, { inputMaxChars }).replace(
		/Promise<unknown>;$/,
		"Promise<CallToolResult>;",
	);
}

function describe(entry) {
	return {
		name: entry.name,
		server: entry.server,
		tool: entry.tool,
		readOnly: entry.readOnly,
		description: entry.description,
		declaration: declaration(entry, 16_000),
		inputSchema: entry.inputSchema,
	};
}

function stripNamespace(name) {
	return String(name ?? "").replace(/^mcp__/, "").replace(/-/g, "_");
}

/** The globals that find tools. They are not tool calls, so codemode_read refuses none of them. */
function discoveryGlobals(entries) {
	const find = (name) => {
		const bare = String(name ?? "").replace(/^tools\./, "");
		return entries.find((entry) => entry.name === bare);
	};
	return [
		{
			name: "describeTool",
			description: "Describe one tool: declaration, input schema, read-only mark; undefined for an unknown name.",
			execute: (name) => {
				const entry = find(name);
				return entry ? describe(entry) : undefined;
			},
		},
		{
			name: "searchTools",
			description: "Find tools whose name or description has each word of the query.",
			spread: true,
			execute: ([query, options]) => {
				if (typeof query !== "string") throw new Error("searchTools() expects a query string");
				const words = query.toLowerCase().split(/\s+/).filter(Boolean);
				const namespace = options?.namespace === undefined ? undefined : stripNamespace(options.namespace);
				const limit = Number.isInteger(options?.limit) && options.limit > 0 ? options.limit : 8;
				return entries
					.filter((entry) => namespace === undefined || stripNamespace(entry.server) === namespace)
					.filter((entry) => {
						const text = `${entry.name} ${entry.description}`.toLowerCase();
						return words.every((word) => text.includes(word));
					})
					.slice(0, limit)
					.map((entry) => ({ name: entry.name, description: entry.description, readOnly: entry.readOnly }));
			},
		},
		{
			name: "describeNamespace",
			description: "Describe one server: { name, description, tools }, or undefined.",
			execute: (name) => {
				const wanted = stripNamespace(name);
				const tools = entries.filter((entry) => stripNamespace(entry.server) === wanted);
				if (tools.length === 0) return undefined;
				return {
					name: `mcp__${tools[0].server}`,
					description: tools[0].serverDescription,
					tools: tools.map((entry) => ({ name: entry.name, readOnly: entry.readOnly })),
				};
			},
		},
	];
}

// The problem lines of the servers come only after a failed script: a call of an unavailable server fails there.
function formatResult(result, problems) {
	const lines = [result.ok ? "Script completed" : "Script failed"];
	const texts = result.output.filter((item) => item.type === "text");
	if (texts.length > 0) {
		lines.push("Output:", texts.map((item) => item.text).join("\n"));
	}
	if (result.ok) {
		// As in Pi, a returned string is shown as it is, another value as JSON.
		if (result.value !== undefined) {
			lines.push("Return value:", typeof result.value === "string" ? result.value : (JSON.stringify(result.value, null, 1) ?? String(result.value)));
		}
	} else {
		lines.push("Script error:", `${result.error.kind}: ${result.error.message}`);
	}
	if (result.calls.length > 0) lines.push(`Tool calls: ${result.calls.map((call) => `${call.name} ${call.status}`).join(", ")}`);
	if (!result.ok) lines.push(...problems);
	return lines.join("\n");
}

/** A text over the budget keeps its start and its end, with one line that names the number of characters cut. */
function limitText(text, maxOutputTokens = DEFAULT_MAX_OUTPUT_TOKENS) {
	const max = maxOutputTokens * CHARS_PER_TOKEN;
	if (text.length <= max) return text;
	const half = Math.floor(max / 2);
	// slice(-0) is the whole text: a budget of 0 keeps no tail.
	return `${text.slice(0, half)}\n…${text.length - 2 * half} characters cut (max_output_tokens ${maxOutputTokens})…\n${text.slice(text.length - half)}`;
}

const failure = (outcome, text) => ({ outcome, result: { isError: true, content: [{ type: "text", text }] } });

/**
 * Run one script. Returns { result: MCP CallToolResult, outcome, calls } for the tool call of agy.
 * The time limit of the script (`timeout_ms`, default 120000) starts here and also covers the wait for the
 * connections of the upstream servers; an abort of signal (a cancel of agy) ends that wait too.
 * @param upstreams an object with tools({ waitMs, signal }) -> { entries, problems, aborted? } (see upstreams.mjs)
 * @param options.secrets the Secrets of the server: the result text loses each secret value before the cut
 */
export async function runScript(mode, script, upstreams, { signal, secrets } = {}) {
	const started = Date.now();
	if (typeof script !== "string") return failure("bad-argument", `${mode}: the argument script must be a string`);
	let parsed;
	try {
		parsed = parseCodemodeSource(script);
	} catch (error) {
		return failure("bad-source", `${mode}: ${error instanceof CodemodeSourceError ? error.message : String(error)}`);
	}
	const timeoutMs = parsed.options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
	const deadline = started + timeoutMs;
	const cancelled = () => failure("cancelled", `${mode}: the call was cancelled; the script did not run`);
	if (signal?.aborted) return cancelled();
	const { entries, problems, aborted } = await upstreams.tools({ waitMs: deadline - Date.now(), signal });
	if (aborted || signal?.aborted) return cancelled();
	const left = deadline - Date.now();
	if (left <= 0) {
		return failure("error:timeout", [`${mode}: the time limit of ${timeoutMs} ms ran out while the servers connected; the script did not run`, ...problems].join("\n"));
	}
	const controller = new AbortController();
	signal?.addEventListener("abort", () => controller.abort(), { once: true });
	let refused;
	const ranBefore = [];
	const tools = entries.map((entry) => ({
		name: entry.name,
		description: entry.readOnly ? `[read-only] ${entry.description}` : entry.description,
		inputSchema: entry.inputSchema,
		execute: async (args, context) => {
			// After a refusal, no call reaches a server, also a read-only call after a caught refusal.
			if (refused) throw new Error(refusalText(refused, ranBefore));
			if (mode === "codemode_read" && !entry.readOnly) {
				refused = entry;
				controller.abort();
				throw new Error(refusalText(entry, ranBefore));
			}
			const value = await entry.call(args && typeof args === "object" && !Array.isArray(args) ? args : {}, context.signal);
			if (mode === "codemode_read") ranBefore.push(entry.name);
			return scriptResult(value);
		},
	}));
	const sandbox = new CodemodeSandbox({
		tools,
		globals: discoveryGlobals(entries),
		timeoutMs: left,
		memoryLimitBytes: MEMORY_LIMIT_BYTES,
	});
	let result;
	try {
		result = await sandbox.execute(parsed.code, { signal: controller.signal });
	} finally {
		await sandbox.close();
	}
	const calls = result.calls.map((call) => call.name);
	if (refused) {
		return {
			outcome: "refused",
			refused: refused.name,
			calls,
			result: { isError: true, content: [{ type: "text", text: refusalText(refused, ranBefore) }] },
		};
	}
	const text = formatResult(result, problems);
	const content = [{ type: "text", text: limitText(secrets ? secrets.redact(text) : text, parsed.options.maxOutputTokens) }];
	for (const item of result.output) {
		if (item.type === "image") content.push({ type: "image", data: item.data, mimeType: item.mimeType });
	}
	return { outcome: result.ok ? "ok" : `error:${result.error.kind}`, calls, result: { isError: !result.ok, content } };
}
