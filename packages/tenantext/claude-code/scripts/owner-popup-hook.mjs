#!/usr/bin/env node
// Stop and UserPromptSubmit launcher for the opt-in owner-task rail.
// Checks trusted opt-in settings before reading stdin. The optional dialog does not require the rail.
// Publishes each event file via atomic rename (mode 0600 inside mode 0700 folder).
// Always writes turn-start events when enabled; always spawns the detached producer on stop
// (the producer's loopback TCP bind is the OS-released single-instance lock, exiting 0 on EADDRINUSE).
// Only a confirmed dialog reminder can block a Stop.
import { fork, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { chmodSync, closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync, writeSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";
import { performance } from "node:perf_hooks";

const MAX_SETTINGS_BYTES = 64 * 1024;
const MAX_STDIN_BYTES = 1024 * 1024;
const MAX_STDIN_MS = 2000;
const EVENT_ADDRESS_RE = /^[A-Za-z0-9._-]+$/;

// Event file name forms (shared between owner-popup-hook.mjs and producer.ts):
// - Stop event: `stop-<16-digit ms>-<8 lowercase hex>.json`
// - Turn-start event: `turn-start-<address>.json` (address uses only `[A-Za-z0-9._-]`, never starts with `-`, not `.` or `..`)
// - Taken event (reader-owned, never written by the hook): `reading-<pid>-<12 lowercase hex>.json`

// Minimal environment forwarded to the detached producer daemon (never HC_TERMINAL_ID or unrelated session keys).
const PRODUCER_ENV_KEYS = [
	"PATH",
	"HOME",
	"USER",
	"LOGNAME",
	"LANG",
	"LC_ALL",
	"LC_CTYPE",
	"TZ",
	"TMPDIR",
	"TEMP",
	"TMP",
	"XDG_CONFIG_HOME",
	"XDG_STATE_HOME",
	"XDG_CACHE_HOME",
	"XDG_DATA_HOME",
	"XDG_RUNTIME_DIR",
	"NODE_EXTRA_CA_CERTS",
	"SSL_CERT_FILE",
	"SSL_CERT_DIR",
	"HC_SOCKET",
	"HC_SCOPE",
	"HC_RUNTIME_DIR",
	"HC_DRAFT_MS",
	"PI_CODING_AGENT_DIR",
	"DECISION_API_KEY",
];

const PRODUCER_GATEWAY_ENV_KEYS = [
	"TENANTEXT_LITELLM_BASE_URL",
	"TENANTEXT_LITELLM_API_KEY",
];

function resolveSettingsPath() {
	const override = process.env.OWNER_POPUP_SETTINGS;
	if (override && isAbsolute(override)) return override;
	const xdg = process.env.XDG_CONFIG_HOME && isAbsolute(process.env.XDG_CONFIG_HOME)
		? process.env.XDG_CONFIG_HOME
		: join(homedir(), ".config");
	return join(xdg, "owner-popup", "settings.json");
}

function resolveStateDir() {
	const override = process.env.OWNER_POPUP_STATE_DIR;
	if (override && isAbsolute(override)) return override;
	const xdg = process.env.XDG_STATE_HOME && isAbsolute(process.env.XDG_STATE_HOME)
		? process.env.XDG_STATE_HOME
		: join(homedir(), ".local", "state");
	return join(xdg, "owner-popup");
}

function isTrustedEntry(targetPath, kind, allowRoot = false) {
	try {
		const st = lstatSync(targetPath);
		if (st.isSymbolicLink()) return null;
		if (kind === "file" && !st.isFile()) return null;
		if (kind === "dir" && !st.isDirectory()) return null;
		if (typeof process.getuid === "function") {
			const uid = process.getuid();
			if (st.uid !== uid && !(allowRoot && st.uid === 0)) return null;
		}
		if ((st.mode & 0o022) !== 0) return null;
		return st;
	} catch {
		return null;
	}
}

function readTrustedSettings(settingsPath) {
	if (!isTrustedEntry(dirname(settingsPath), "dir")) return null;
	const fileStat = isTrustedEntry(settingsPath, "file");
	if (!fileStat || fileStat.size > MAX_SETTINGS_BYTES) return null;

	try {
		const parsed = JSON.parse(readFileSync(settingsPath, "utf8"));
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
		if (parsed.enabled !== true) return null;
		if (typeof parsed.kitRoot !== "string" || !isAbsolute(parsed.kitRoot)) return null;

		const kitRoot = parsed.kitRoot;
		const relDirs = ["packages", "tenantext", "owner-popup"];
		if (!isTrustedEntry(kitRoot, "dir", true)) return null;
		let cur = kitRoot;
		for (const part of relDirs) {
			cur = join(cur, part);
			if (!isTrustedEntry(cur, "dir", true)) return null;
		}
		const producerPath = join(cur, "producer.ts");
		if (!isTrustedEntry(producerPath, "file", true)) return null;

		return { settings: parsed, producerPath };
	} catch {
		return null;
	}
}

function buildProducerEnv(source, includeGatewayEnv = false) {
	const out = {};
	for (const key of PRODUCER_ENV_KEYS) {
		if (source[key] !== undefined) out[key] = source[key];
	}
	if (includeGatewayEnv) {
		for (const key of PRODUCER_GATEWAY_ENV_KEYS) {
			if (source[key] !== undefined) out[key] = source[key];
		}
	}
	if (source.OWNER_POPUP_STATE_DIR && isAbsolute(source.OWNER_POPUP_STATE_DIR)) {
		out.OWNER_POPUP_STATE_DIR = source.OWNER_POPUP_STATE_DIR;
	}
	return out;
}

function appendHookEvent(stateDir, entry) {
	const logPath = join(stateDir, "producer-events.jsonl");
	let fd;
	try {
		const flags = constants.O_WRONLY | constants.O_APPEND | constants.O_CREAT | (constants.O_NOFOLLOW ?? 0);
		fd = openSync(logPath, flags, 0o600);
		const st = fstatSync(fd);
		if (!st.isFile()) return;
		if (typeof process.getuid === "function" && st.uid !== process.getuid()) return;
		if ((st.mode & 0o022) !== 0) return;
		writeSync(fd, `${JSON.stringify(entry)}\n`);
	} catch {
		// Never fail or emit noise into Claude Code hooks.
	} finally {
		if (fd !== undefined) {
			try {
				closeSync(fd);
			} catch {
				// ignore
			}
		}
	}
}

function readBoundedStdinJson(maxBytes = MAX_STDIN_BYTES, timeoutMs = MAX_STDIN_MS) {
	return new Promise((resolveDone) => {
		const chunks = [];
		let total = 0;
		let settled = false;

		const finish = (value) => {
			if (settled) return;
			settled = true;
			clearTimeout(timer);
			process.stdin.off("data", onData);
			process.stdin.off("end", onEnd);
			process.stdin.off("error", onError);
			process.stdin.pause();
			resolveDone(value);
		};

		const timer = setTimeout(() => finish(null), timeoutMs);
		timer.unref();

		const onData = (chunk) => {
			const buf = typeof chunk === "string" ? Buffer.from(chunk, "utf8") : chunk;
			total += buf.length;
			if (total > maxBytes) {
				finish(null);
				return;
			}
			chunks.push(buf);
		};
		const onEnd = () => {
			try {
				const text = Buffer.concat(chunks).toString("utf8").trim();
				finish(text ? JSON.parse(text) : {});
			} catch {
				finish(null);
			}
		};
		const onError = () => finish(null);

		process.stdin.on("data", onData);
		process.stdin.on("end", onEnd);
		process.stdin.on("error", onError);
		process.stdin.resume();
	});
}

function writeEventAtomically(eventsDir, finalName, payload) {
	mkdirSync(eventsDir, { recursive: true, mode: 0o700 });
	const dirStat = isTrustedEntry(eventsDir, "dir");
	if (!dirStat) return false;
	chmodSync(eventsDir, 0o700);

	const tmpPath = join(eventsDir, `.tmp-${process.pid}-${randomBytes(6).toString("hex")}`);
	const finalPath = join(eventsDir, finalName);
	try {
		writeFileSync(tmpPath, JSON.stringify(payload), { flag: "wx", mode: 0o600 });
		chmodSync(tmpPath, 0o600);
		renameSync(tmpPath, finalPath);
		return true;
	} catch {
		try {
			unlinkSync(tmpPath);
		} catch {
			// ignore
		}
		return false;
	}
}

// Keep the original input here. A missing, broken or stalled check must not swallow a rail event.
async function dialogReason(script, input) {
	// stop_hook_active is the primary loop guard. Named tasks can inherit a coordinator pane.
	if (input.stop_hook_active !== false || input.agent_id ||
		(input.agent_type !== undefined && input.agent_type !== "coordinator")) return;
	// Only a cheap filter before the fork: each report holds one of these lines. The shared module decides (dialog.ts).
	if (!/^(?:\*\*(?:REPORT|OUTCOME)\b|## (?:Owner|Agent|Next|✓ Done|✗ Failed|» Running|! Blocked|\? Not verified)$)/m.test(input.last_assistant_message)) return;
	return new Promise((resolve) => {
		const check = fork(script, { detached: true, stdio: "ignore" });
		let reason;
		const fail = () => {
			clearTimeout(deadline);
			// Stop the entire lookup group. Do not wait for child exit to allow the Stop.
			check.unref();
			check.channel?.unref();
			if (check.pid && check.exitCode === null && check.signalCode === null) {
				try { process.kill(-check.pid, "SIGKILL"); } catch { check.kill("SIGKILL"); }
			}
			resolve();
		};
		const deadline = setTimeout(fail, 1500);
		check.once("message", value => { if (typeof value === "string") reason = value; });
		check.once("error", fail);
		check.once("close", code => { clearTimeout(deadline); resolve(code === 0 ? reason : undefined); });
		check.send(input);
	});
}

async function ownerPopup(mode, dialogPath) {
	if (mode !== "stop" && mode !== "turn-start") return;
	// A `claude -p` or SDK run that a hook or a tool of the coordinator starts inherits HC_TERMINAL_ID; its
	// turns are not turns of the coordinator, and its Stop would end the receipt of a delivered answer.
	if (/^sdk-/.test(String(process.env.CLAUDE_CODE_ENTRYPOINT ?? ""))) return;

	const address = String(process.env.HC_TERMINAL_ID ?? "").trim();
	const valid = address && !address.startsWith("-") && address !== "." && address !== ".." && EVENT_ADDRESS_RE.test(address);
	const trusted = valid && readTrustedSettings(resolveSettingsPath());
	let reportText;
	if (mode === "stop") {
		const dialog = dialogPath && process.env.TENANTEXT_END_TURN_DIALOG?.trim().toLowerCase() !== "off";
		if (!trusted && !dialog) return;
		const input = await readBoundedStdinJson();
		if (!input || typeof input !== "object" || Array.isArray(input)) return;
		// The registered hook owns the final Stop even if the optional script is absent.
		if (dialogPath !== undefined ? input.hook_event_name !== "Stop" : input.stop_hook_active === true) return;
		reportText = input.last_assistant_message;
		if (typeof reportText !== "string" || !reportText.trim()) return;
		const reason = dialog && await dialogReason(dialogPath, input).catch(() => undefined);
		if (reason) {
			console.log(JSON.stringify({ decision: "block", reason }));
			return;
		}
	}
	if (!trusted) return;

	const { settings, producerPath } = trusted;
	const stateDir = resolveStateDir();
	const eventsDir = join(stateDir, "events");

	const ensurePrivateStateDir = () => {
		mkdirSync(stateDir, { recursive: true, mode: 0o700 });
		return Boolean(isTrustedEntry(stateDir, "dir"));
	};

	if (mode === "turn-start") {
		if (!ensurePrivateStateDir()) return;
		const timeMs = performance.timeOrigin + performance.now();
		writeEventAtomically(eventsDir, `turn-start-${address}.json`, {
			type: "turn_start",
			address,
			timeMs,
			at: new Date(timeMs).toISOString(),
		});
		return;
	}

	if (!ensurePrivateStateDir()) return;
	const timeMs = performance.timeOrigin + performance.now();
	const stopName = `stop-${String(Math.floor(timeMs)).padStart(16, "0")}-${randomBytes(4).toString("hex")}.json`;
	const wrote = writeEventAtomically(eventsDir, stopName, {
		type: "stop",
		address,
		reportText,
		timeMs,
		at: new Date(timeMs).toISOString(),
	});
	if (!wrote) return;

	const args = [producerPath, "--events-dir", eventsDir, "--state-dir", stateDir];
	if (Number.isInteger(settings.port) && settings.port > 0 && settings.port <= 65535) {
		args.push("--port", String(settings.port));
	}
	if (typeof settings.lockFile === "string" && isAbsolute(settings.lockFile)) {
		args.push("--lock-file", settings.lockFile);
	}
	const invalidWriterKeys = [];
	let validPiBin;
	let validPiAgentDir;
	let validWriterModel;
	if (Object.hasOwn(settings, "piBin")) {
		if (typeof settings.piBin === "string" && isAbsolute(settings.piBin) && !/[\x00-\x1f\x7f]/.test(settings.piBin)) {
			validPiBin = settings.piBin;
		} else {
			invalidWriterKeys.push("piBin");
		}
	}
	if (Object.hasOwn(settings, "piAgentDir")) {
		if (typeof settings.piAgentDir === "string" && isAbsolute(settings.piAgentDir) && !/[\x00-\x1f\x7f]/.test(settings.piAgentDir)) {
			validPiAgentDir = settings.piAgentDir;
		} else {
			invalidWriterKeys.push("piAgentDir");
		}
	}
	if (Object.hasOwn(settings, "writerModel")) {
		if (typeof settings.writerModel === "string") {
			const writerModel = settings.writerModel.trim();
			if (writerModel && !writerModel.startsWith("-") && !/[\s\x00-\x1f\x7f]/.test(writerModel)) {
				validWriterModel = writerModel;
			} else {
				invalidWriterKeys.push("writerModel");
			}
		} else {
			invalidWriterKeys.push("writerModel");
		}
	}
	const includeGatewayEnv = invalidWriterKeys.length === 0 && Boolean(validWriterModel?.startsWith("litellm-codex/"));
	if (invalidWriterKeys.length > 0) {
		args.push("--no-writer");
		appendHookEvent(stateDir, {
			at: new Date(timeMs).toISOString(),
			event: "writer",
			address,
			result: `invalid settings (${invalidWriterKeys.join(", ")}); writer disabled`,
		});
	} else {
		if (validPiBin) args.push("--pi-bin", validPiBin);
		if (validPiAgentDir) args.push("--pi-agent-dir", validPiAgentDir);
		if (validWriterModel) args.push("--writer-model", validWriterModel);
	}
	const child = spawn(process.execPath, args, {
		detached: true,
		stdio: "ignore",
		env: buildProducerEnv(process.env, includeGatewayEnv),
	});
	child.unref();
}

try {
	await ownerPopup(process.argv[2], process.argv[3]);
} catch {
	// Never fail or emit noise into Claude Code hooks.
}
