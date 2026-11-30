// A small MCP server over stdio: newline-delimited JSON-RPC 2.0 on stdin and stdout. It answers initialize, ping,
// tools/list and tools/call, and takes notifications/cancelled. Each other request gets "method not found".
import { LATEST_PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS } from "@earendil-works/pi-mcp";

const METHOD_NOT_FOUND = -32601;
const INVALID_PARAMS = -32602;
const INTERNAL_ERROR = -32603;
const PARSE_ERROR = -32700;
const INVALID_REQUEST = -32600;
// The longest stdin line that the server reads. A longer line is dropped up to its newline, with one error reply.
export const MAX_LINE_BYTES = 4 * 1024 * 1024;

/**
 * @param options.info { name, version } of the server
 * @param options.listTools () => Promise<Tool[]>
 * @param options.callTool (name, args, { signal }) => Promise<CallToolResult>
 * @param options.input, options.output the streams (default: stdin, stdout)
 * @param options.onEnd called once when the input ends
 * @param options.redact (text) => text, for each free text before it is written: the message of an error, the
 *   description of a tool of tools/list and the text of a content item of tools/call (default: none). The protocol
 *   fields stay: ids, method names, tool names, schemas, annotations and the other fixed fields.
 * @param options.maxLineBytes the longest line (default MAX_LINE_BYTES)
 */
export function serveStdio({
	info,
	listTools,
	callTool,
	input = process.stdin,
	output = process.stdout,
	onEnd,
	redact = (message) => message,
	maxLineBytes = MAX_LINE_BYTES,
}) {
	const running = new Map();
	const send = (message) => output.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
	const fail = (id, code, text) => send({ id, error: { code, message: redact(text) } });
	const text = (value) => (typeof value === "string" ? redact(value) : value);

	async function request(id, method, params) {
		if (method === "initialize") {
			const asked = params?.protocolVersion;
			const protocolVersion = SUPPORTED_PROTOCOL_VERSIONS.includes(asked) ? asked : LATEST_PROTOCOL_VERSION;
			return { protocolVersion, capabilities: { tools: {} }, serverInfo: info };
		}
		if (method === "ping") return {};
		if (method === "tools/list") {
			const tools = await listTools();
			return { tools: tools.map((tool) => ({ ...tool, description: text(tool.description) })) };
		}
		if (method === "tools/call") {
			if (typeof params?.name !== "string") throw Object.assign(new Error("tools/call needs a tool name"), { code: INVALID_PARAMS });
			const controller = new AbortController();
			running.set(id, controller);
			try {
				const result = await callTool(params.name, params.arguments ?? {}, { signal: controller.signal });
				if (!Array.isArray(result?.content)) return result;
				return { ...result, content: result.content.map((item) => (item?.type === "text" ? { ...item, text: text(item.text) } : item)) };
			} finally {
				running.delete(id);
			}
		}
		throw Object.assign(new Error(`method not found: ${method}`), { code: METHOD_NOT_FOUND });
	}

	function handle(message) {
		if (typeof message !== "object" || message === null || message.jsonrpc !== "2.0") {
			fail(message?.id ?? null, INVALID_REQUEST, "not a JSON-RPC 2.0 message");
			return;
		}
		const hasId = Object.hasOwn(message, "id");
		if (!Object.hasOwn(message, "method")) {
			// A response (this server sends no request, so it ignores one); else an invalid request.
			if (!Object.hasOwn(message, "result") && !Object.hasOwn(message, "error")) {
				fail(hasId ? message.id : null, INVALID_REQUEST, "the message has no method");
			}
			return;
		}
		if (typeof message.method !== "string") {
			if (hasId) fail(message.id, INVALID_REQUEST, "the method must be a string");
			return;
		}
		if (!hasId) {
			if (message.method === "notifications/cancelled") running.get(message.params?.requestId)?.abort();
			return;
		}
		request(message.id, message.method, message.params).then(
			(result) => send({ id: message.id, result }),
			(error) => fail(message.id, error.code ?? INTERNAL_ERROR, error.message ?? String(error)),
		);
	}

	function line(text) {
		if (!text.trim()) return;
		let message;
		try {
			message = JSON.parse(text);
		} catch {
			fail(null, PARSE_ERROR, "the line is not valid JSON");
			return;
		}
		for (const one of Array.isArray(message) ? message : [message]) handle(one);
	}

	// The lines of stdin, each at most maxLineBytes long; the bytes of a longer line are not kept.
	let chunks = [];
	let size = 0;
	let dropping = false;
	const onData = (chunk) => {
		let rest = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
		while (rest.length > 0) {
			const end = rest.indexOf(0x0a);
			const part = end < 0 ? rest : rest.subarray(0, end);
			if (!dropping && size + part.length > maxLineBytes) {
				dropping = true;
				chunks = [];
				size = 0;
				fail(null, INVALID_REQUEST, `the line is longer than ${maxLineBytes} bytes; the server dropped it`);
			}
			if (!dropping) {
				chunks.push(part);
				size += part.length;
			}
			if (end < 0) break;
			if (!dropping) line(Buffer.concat(chunks).toString("utf8").replace(/\r$/, ""));
			chunks = [];
			size = 0;
			dropping = false;
			rest = rest.subarray(end + 1);
		}
	};
	let ended = false;
	const onClose = () => {
		if (ended) return;
		ended = true;
		if (!dropping && size > 0) line(Buffer.concat(chunks).toString("utf8").replace(/\r$/, ""));
		onEnd?.();
	};
	input.on("data", onData);
	input.on("end", onClose);
	input.on("close", onClose);
	return {
		close: () => {
			input.off("data", onData);
			onClose();
		},
	};
}
