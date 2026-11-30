// The connections to the upstream MCP servers, with the MCP client of Pi (@earendil-works/pi-mcp).
// A server connects at the first use (tools/list or a script) and stays connected; a failed or dropped connection
// is tried again at the next use. The resolved credentials go only into the transport, and into the Secrets of the
// server for the redaction. A `!` value runs without a block of the event loop (lib/values.mjs), so that a request
// waits for it only until its own time limit or cancel.
//
// A connection that fails gives a problem line with the server name and a short fixed reason only: the message of
// an upstream error can hold an excerpt of an HTTP error body. The full message goes to `report` (standard error).
import { resolve } from "node:path";
import {
	createMcpToolName,
	McpAuthRequiredError,
	McpClient,
	McpHttpError,
	McpTimeoutError,
	normalizeMcpInputSchema,
	StdioTransport,
	StreamableHttpTransport,
} from "@earendil-works/pi-mcp";
import { toolExposure } from "./config.mjs";
import { expandHome, resolveValues, Secrets, ValueError } from "./values.mjs";

const CLIENT = { name: "tenant-kit-agy-codemode", version: "0.1.0" };
const DEFAULT_TIMEOUT_S = 60;
// A stdio upstream gets 500 ms after its stdin closes, then SIGTERM, then SIGKILL after this time (pi-mcp).
// server.mjs waits longer than the sum before it exits, so that the kill step runs.
export const STDIO_CLOSE_TIMEOUT_MS = 1000;
export const STDIO_KILL_AFTER_MS = 500 + STDIO_CLOSE_TIMEOUT_MS;

async function transportOf(server, values) {
	const { name, kind, config } = server;
	if (kind === "http") {
		return new StreamableHttpTransport({ url: config.url, headers: await resolveValues(config.headers, `server ${name} header`, values) });
	}
	return new StdioTransport({
		command: expandHome(config.command),
		args: config.args?.map(expandHome),
		cwd: resolve(process.cwd(), expandHome(config.cwd ?? ".")),
		env: (await resolveValues(config.env, `server ${name} env`, values)) ?? {},
		stderr: "pipe",
		closeTimeoutMs: STDIO_CLOSE_TIMEOUT_MS,
	});
}

function message(error) {
	return error instanceof Error ? error.message : String(error);
}

/** The short fixed reason of a failed connection: no text of the upstream server. */
function reasonOf(error) {
	if (error instanceof ValueError) return "a value of its env or headers does not resolve";
	if (error instanceof McpAuthRequiredError) return "it asks for authentication";
	if (error instanceof McpHttpError) return `it answered with the HTTP status ${Number.isInteger(error.status) ? error.status : "of an error"}`;
	if (error instanceof McpTimeoutError) return "it did not answer in time";
	if (error?.code === "ENOENT") return "its command was not found";
	return "the connection failed";
}

/** An abort of the signal as a promise that resolves to { aborted: true }; never for no signal. */
function aborted(signal) {
	if (!signal) return new Promise(() => {});
	if (signal.aborted) return Promise.resolve({ aborted: true });
	return new Promise((done) => signal.addEventListener("abort", () => done({ aborted: true }), { once: true }));
}

export class Upstreams {
	/**
	 * @param servers the entries of loadServers()
	 * @param readOnly Map<server, Set<tool>> of the list file
	 * @param options.env the environment of the `env` and `headers` values (default: this process)
	 * @param options.secrets the Secrets that get each resolved value
	 * @param options.report (line) => void for the detail of a failed connection (default: standard error)
	 */
	constructor(servers, readOnly, { env = process.env, problems = [], secrets = new Secrets(), report } = {}) {
		this.servers = servers;
		this.readOnly = readOnly;
		this.env = env;
		this.secrets = secrets;
		this.report = report ?? ((line) => process.stderr.write(`agy-codemode: ${secrets.redact(line)}\n`));
		this.fixedProblems = problems;
		/** name -> Promise<{ client, tools } | { error }> */
		this.states = new Map();
		/**
		 * Each { client, transport, exited } whose transport has not closed: a connecting, connected or closing
		 * connection. An entry leaves the set when its transport closes (a stdio child has exited), not when its
		 * client closes, so that close() waits for the kill step of a child that ignores the end of its stdin.
		 */
		this.open = new Set();
		this.closed = false;
		/** close() aborts it: a running `!` value command ends. */
		this.stopping = new AbortController();
	}

	connect(server) {
		const known = this.states.get(server.name);
		if (known) return known;
		if (this.closed) return Promise.resolve({ error: "the server closes" });
		const timeoutMs = (server.config.timeout ?? DEFAULT_TIMEOUT_S) * 1000;
		// forget() runs only after an await of the function below, so state is set then.
		const forget = () => {
			if (this.states.get(server.name) === state) this.states.delete(server.name);
		};
		const state = (async () => {
			const client = new McpClient({ ...CLIENT, requestTimeoutMs: timeoutMs });
			client.onClose(forget);
			try {
				const transport = await transportOf(server, { env: this.env, secrets: this.secrets, signal: this.stopping.signal });
				if (this.closed) return { error: "the server closes" };
				this.track(client, transport);
				await client.connect(transport);
				const tools = await client.listTools();
				return { client, tools };
			} catch (error) {
				if (!this.closed) this.report(`the server ${server.name} is not available: ${message(error)}`);
				await client.close().catch(() => {});
				forget();
				return { error: reasonOf(error) };
			}
		})();
		this.states.set(server.name, state);
		return state;
	}

	/** Keep the connection in this.open until its transport closes. */
	track(client, transport) {
		const entry = { client, transport };
		entry.exited = new Promise((done) => transport.onClose(done)).then(() => this.open.delete(entry));
		this.open.add(entry);
	}

	/**
	 * Each reachable tool: { server, tool, name, readOnly, description, inputSchema, call(args, signal) }, and the
	 * problem lines. waitMs bounds the wait for a connection; a server that is not ready then is a problem line.
	 * An abort of signal ends the wait: the result is then { aborted: true }.
	 */
	async tools({ waitMs, signal } = {}) {
		const problems = [...this.fixedProblems];
		let timer;
		const late = waitMs === undefined ? undefined : new Promise((done) => {
			timer = setTimeout(() => done({ late: true }), Math.max(0, waitMs));
		});
		const stop = aborted(signal);
		const results = await Promise.race([
			stop,
			Promise.all(
				this.servers.map(async (server) => {
					const pending = this.connect(server);
					const state = await Promise.race(late ? [pending, late, stop] : [pending, stop]);
					return { server, state };
				}),
			),
		]);
		clearTimeout(timer);
		if (results.aborted || signal?.aborted) return { aborted: true, entries: [], problems };
		const taken = new Set();
		const entries = [];
		for (const { server, state } of results) {
			if (state.late) {
				problems.push(`The server ${server.name} is not connected yet.`);
				continue;
			}
			if (state.error) {
				problems.push(`The server ${server.name} is not available: ${state.error}. The detail is on the standard error of the codemode server.`);
				continue;
			}
			const marked = this.readOnly.get(server.name) ?? new Set();
			for (const tool of state.tools) {
				if (toolExposure(server.config, tool.name) === "hidden") continue;
				const name = createMcpToolName(server.name, tool.name, (candidate) => taken.has(candidate));
				taken.add(name);
				const timeoutMs = (server.config.timeout ?? DEFAULT_TIMEOUT_S) * 1000;
				entries.push({
					server: server.name,
					serverDescription: server.config.description ?? state.client.instructions?.split("\n")[0] ?? "",
					tool: tool.name,
					name,
					readOnly: marked.has(tool.name),
					description: tool.description?.trim() || tool.title || `MCP tool ${tool.name} of the server ${server.name}`,
					inputSchema: normalizeMcpInputSchema(tool.inputSchema),
					call: (args, callSignal) => state.client.callTool(tool.name, args, { signal: callSignal, timeoutMs }),
				});
			}
		}
		return { entries, problems };
	}

	/**
	 * Close each connection at once, also one that still connects or already closes, and wait until each transport
	 * has closed: a stdio child has exited, after the kill step when it ignores the end of its stdin and SIGTERM.
	 * No later connection starts, and a running `!` value command ends.
	 */
	async close() {
		this.closed = true;
		this.stopping.abort();
		this.states.clear();
		await Promise.all(
			[...this.open].map(async ({ client, transport, exited }) => {
				await client.close().catch(() => {});
				await transport.close().catch(() => {});
				await exited;
			}),
		);
	}
}
