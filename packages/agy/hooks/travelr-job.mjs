#!/usr/bin/env node
// SessionStart launcher for Travelr session jobs (Antigravity CLI, agy).
// Reads stdin with size and time bounds, starts `servr travelr job` detached with no wait
// and no output, and exits 0 on every path.
import { spawn } from "node:child_process";

// Test seam, not a setting: skip launching `servr travelr job` during test runs.
if (process.env.SERVR_TRAVELR_NO_JOB === "1") process.exit(0);

const MAX_STDIN_BYTES = 1024 * 1024;
const MAX_STDIN_MS = 2000;

function readStdinBounded() {
	return new Promise((resolve) => {
		const chunks = [];
		let total = 0;
		let settled = false;
		const finish = (value) => {
			if (settled) return;
			settled = true;
			clearTimeout(timer);
			process.stdin.removeListener("data", onData);
			process.stdin.removeListener("end", onEnd);
			process.stdin.removeListener("error", onError);
			process.stdin.destroy();
			resolve(value);
		};
		const timer = setTimeout(() => finish(null), MAX_STDIN_MS);
		timer.unref();
		const onData = (chunk) => {
			const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
			total += buf.length;
			if (total > MAX_STDIN_BYTES) {
				finish(null);
				return;
			}
			chunks.push(buf);
		};
		const onEnd = () => {
			try {
				const text = Buffer.concat(chunks).toString("utf8").trim();
				finish(text ? JSON.parse(text) : null);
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

function firstString(...values) {
	for (const value of values) {
		if (typeof value === "string" && value.trim()) return value.trim();
	}
	return "";
}

try {
	const input = await readStdinBounded();
	if (input && typeof input === "object" && !Array.isArray(input)) {
		const workspaces = Array.isArray(input.workspacePaths) ? input.workspacePaths : [];
		const cwd = firstString(input.cwd, ...workspaces) || process.cwd();
		const args = ["travelr", "job", "--harness", "agy", "--cwd", cwd];
		const sessionId = firstString(input.conversationId, input.conversation_id, input.session_id);
		if (sessionId) args.push("--session", sessionId);
		const transcript = firstString(input.transcriptPath, input.transcript_path);
		if (transcript) args.push("--transcript", transcript);
		const child = spawn("servr", args, { detached: true, stdio: "ignore" });
		child.on("error", () => {});
		child.unref();
	}
} catch {
	// servr is optional; never block agy session start or emit output.
}
process.exit(0);
