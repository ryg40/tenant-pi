// Tests of the OpenViking hook adapters for agy that need no OpenViking plugin and no network.
// Run: node --test 'tests/*.test.mjs'
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, readFile, readdir, rm, utimes, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
	COMMIT_MISS_LIMIT, filteredState, loadPlugin, parseTranscript, stepsToTurns, sweepIdleCommits, withStateLock, writeState,
} from "../hooks/openviking-lib.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const hooks = join(here, "..", "hooks");
const fixture = join(here, "fixtures", "agy-transcript.jsonl");

function runHook(name, stdin, env = {}) {
	return new Promise((resolve) => {
		const child = execFile("node", [join(hooks, name)], { env: { ...process.env, ...env }, timeout: 30000 },
			(error, stdout, stderr) => resolve({ code: error ? error.code ?? 1 : 0, stdout, stderr }));
		child.stdin.end(stdin);
	});
}

test("transcript conversion keeps the user text and the final assistant text of each turn, in order", async () => {
	const turns = stepsToTurns(parseTranscript(await readFile(fixture, "utf8")));
	assert.deepEqual(
		turns.map(({ user, assistant }) => ({ user, assistant })),
		[
			{
				user: '<hc from="pane-1 coordinator">First prompt: please check the hook.</hc>',
				assistant: "The hook works: it blocked the command.",
			},
			{
				user: "Second prompt: what is in my memory about Herdr?",
				assistant: "Herdr worker panes default to Claude Opus with medium thinking.",
			},
			{ user: "Third prompt, still running.", assistant: null },
		],
	);
});

test("OpenViking loads lib first and falls back to scripts/shared in an older plugin", async () => {
	const root = await mkdtemp(join(tmpdir(), "agy-ov-layout-"));
	const saved = process.env.AGY_OV_PLUGIN_ROOT;
	process.env.AGY_OV_PLUGIN_ROOT = root;
	try {
		for (const layout of ["scripts/shared", "lib"]) {
			const dir = join(root, layout);
			await mkdir(dir, { recursive: true });
			const modules = ["agent-hook-runtime", "session-model", "capture-utils", "input-filters"];
			for (const [index, name] of modules.entries()) {
				await writeFile(join(dir, name + ".mjs"), `export const source${index} = "${layout}";\n`);
			}
			const plugin = await loadPlugin();
			for (const index of modules.keys()) assert.equal(plugin[`source${index}`], layout);
		}
	} finally {
		if (saved === undefined) delete process.env.AGY_OV_PLUGIN_ROOT;
		else process.env.AGY_OV_PLUGIN_ROOT = saved;
		await rm(root, { recursive: true, force: true });
	}
});

test("each OpenViking hook fails open when the plugin folder is gone", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-test-"));
	const input = JSON.stringify({
		conversationId: "conversation-1", cwd: home, lastUserInput: "a prompt", invocationNum: 0,
		transcriptPath: join(home, "transcript.jsonl"),
	});
	try {
		for (const name of ["openviking-capture.mjs", "openviking-session-start.mjs", "openviking-prompt-recall.mjs"]) {
			const { code, stdout, stderr } = await runHook(name, input, {
				HOME: home, AGY_OV_STATE_DIR: join(home, "state"), AGY_OV_PLUGIN_ROOT: join(home, "no-plugin"),
			});
			assert.equal(code, 0, `${name}: ${stderr}`);
			const output = JSON.parse(stdout);
			assert.ok(output && typeof output === "object" && !Array.isArray(output), name);
		}
	} finally {
		await rm(home, { recursive: true, force: true });
	}
});

test("the commit sweep commits each sent batch once, never the current, a locked or an empty conversation, and deletes only old settled state", async () => {
	const home = await mkdtemp(join(tmpdir(), "agy-ov-sweep-"));
	const env = { AGY_OV_STATE_DIR: join(home, "state"), OPENVIKING_PENDING_DIR: join(home, "pending"), AGY_OV_DRY_RUN: undefined };
	const saved = Object.fromEntries(Object.keys(env).map((key) => [key, process.env[key]]));
	const setEnv = (values) => {
		for (const [key, value] of Object.entries(values)) {
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
	};
	const calls = [];
	const plugin = {
		deriveHarnessSessionId: (prefix, id) => `${prefix}${id}`,
		makeAgentFetchJSON: () => ({ fetchJSON: async () => ({}) }),
		replayPending: async () => ({}),
		commitAgentSession: async (_fetchJSON, sessionId) => {
			calls.push(sessionId);
			if (sessionId === "agy-missing") return { ok: false, status: 404 };
			// A retryable failure that could not be queued: the batch stays due.
			if (sessionId === "agy-stuck") return { ok: false, pendingEnqueueFailed: true };
			return { ok: true };
		},
	};
	const sent = { lastUserStep: 3, sentStep: 3 };
	const committed = { ...sent, committedStep: 3 };
	const transcript = (name) => join(home, "transcripts", `${name}.jsonl`);
	// Each state file, by conversation id.
	const files = {
		due: sent,
		current: sent,
		missing: sent,
		locked: sent,
		"sent-nothing": filteredState({}, 5),
		"filtered-after-send": filteredState(sent, 5),
		"filtered-after-commit": filteredState(committed, 5),
		young: { ...committed, transcriptPath: transcript("young") },
		old: { ...committed, transcriptPath: transcript("old") },
		// No recorded transcript: the activity of the conversation is unknown.
		"old-no-transcript": committed,
		// A write of its session is still in the pending queue.
		"old-queued": { ...committed, transcriptPath: transcript("old-queued") },
		stuck: { ...sent, transcriptPath: transcript("stuck") },
	};
	// The time since the last activity of each state file and its transcript: one hour (idle for the sweep), or 15 days.
	const hour = 60 * 60 * 1000;
	const ages = Object.fromEntries(["old", "old-no-transcript", "old-queued", "stuck"].map((name) => [name, 15 * 24 * hour]));
	const idle = async () => {
		for (const [name, state] of Object.entries(files)) {
			const when = new Date(Date.now() - (ages[name] ?? hour));
			for (const path of [join(env.AGY_OV_STATE_DIR, `${name}.json`), state.transcriptPath]) {
				if (!path) continue;
				await utimes(path, when, when).catch((error) => {
					if (error?.code !== "ENOENT") throw error;
				});
			}
		}
	};
	const sweep = () => sweepIdleCommits(plugin, {}, "current", { cwd: home, deadline: Date.now() + 10_000 });
	const count = (name) => calls.filter((id) => id === `agy-${name}`).length;
	try {
		setEnv(env);
		await mkdir(join(home, "transcripts"));
		for (const [name, state] of Object.entries(files)) {
			await writeState(name, state);
			if (state.transcriptPath) await writeFile(state.transcriptPath, "");
		}
		await mkdir(env.OPENVIKING_PENDING_DIR);
		await writeFile(join(env.OPENVIKING_PENDING_DIR, "old-queued.json"), JSON.stringify({ type: "message", sessionId: "agy-old-queued" }));
		// The first sweep runs while a capture of "locked" holds its lock.
		await idle();
		await withStateLock("locked", sweep);
		assert.equal(count("locked"), 0, "a sweep commits no conversation whose lock is taken");
		// A 404 answer writes the state file again, so each later sweep first makes the files idle again.
		for (let run = 0; run < COMMIT_MISS_LIMIT; run++) {
			await idle();
			await sweep();
		}
		const commits = {
			due: 1,
			current: 0,
			missing: COMMIT_MISS_LIMIT,
			locked: 1,
			"sent-nothing": 0,
			"filtered-after-send": 1,
			"filtered-after-commit": 0,
			young: 0,
			old: 0,
		};
		assert.deepEqual(Object.fromEntries(Object.keys(commits).map((name) => [name, count(name)])), commits);
		const left = new Set(await readdir(env.AGY_OV_STATE_DIR));
		assert.equal(left.has("old.json"), false, "the old state file with nothing to commit is deleted");
		for (const name of ["due", "current", "missing", "locked", "filtered-after-send", "stuck", "young", "old-no-transcript", "old-queued"]) {
			assert.equal(left.has(`${name}.json`), true, `the state file of ${name} stays`);
		}
	} finally {
		setEnv(saved);
		await rm(home, { recursive: true, force: true });
	}
});
