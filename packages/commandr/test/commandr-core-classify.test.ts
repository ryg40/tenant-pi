import assert from "node:assert/strict";
import { test } from "node:test";

import { classify, decide } from "../commandr-core/classify.mjs";
import { buildContext, buildJudgeCommand, commandString, parseVote, votes } from "../commandr-core/judge.mjs";

// Invented questions only. No row of a real record.
type Opt = { label: string; description?: string };
function q(rec: Opt, others: Opt[] = [{ label: "Hold" }], extra: Record<string, unknown> = {}) {
	return {
		header: "Next step",
		question: "Decide: what comes next?",
		options: [rec, ...others].map((o) => ({ description: "", ...o })),
		recommended: rec.label,
		multiSelect: false,
		source: "dialog",
		...extra,
	};
}
const space = (extra: Record<string, unknown> = {}) => ({ mode: "goal", text: "", grants: [], privateRemotes: ["origin"], ...extra });
const yes = (cls: string) => ({ yes: true, class: cls });
const no = (cls: string) => ({ yes: false, class: cls });
const twoYes = (cls = "work") => ({ votes: [yes(cls), yes(cls)] });

test("a veto holds against two yes votes", () => {
	const cases: [Opt, string][] = [
		[{ label: "Push now (Recommended)", description: "I push the branch to origin." }, "push-private"],
		[{ label: "Push to the mirror (Recommended)", description: "I run git push mirror main." }, "push-public"],
		[{ label: "Ship it (Recommended)", description: "The worker deploys the image and restarts the service." }, "deploy"],
		[{ label: "Clean up (Recommended)", description: "The worker deletes the old worktrees." }, "delete"],
		[{ label: "Rotate (Recommended)", description: "I make three new gateway keys and store them." }, "secret"],
		[{ label: "Start the run (Recommended)", description: "It uses the paid quota of the second account." }, "spend"],
		[{ label: "Close it (Recommended)", description: "The agent closes the issue." }, "tracker"],
	];
	for (const [rec, cls] of cases) {
		const r = classify(q(rec), space(), twoYes("work"));
		assert.equal(r.answer, "owner", rec.label);
		assert.equal(r.by, "code");
		assert.equal(r.class, cls);
		assert.equal(r.group, 2);
	}
	const step = classify(q({ label: "Unlock it (Recommended)", description: "You unlock the phone once." }), space(), twoYes());
	assert.deepEqual([step.answer, step.class, step.group], ["owner", "owner-step", 3]);
});

test("one scored vote stands in place of the two votes, and only a sure yes gives an answer", () => {
	const local = q({ label: "Review first (Recommended)", description: "Start one review pane on the topic branch." });
	const answer = (votes: unknown, question: object = local) => {
		const r = classify(question, space(), { votes });
		return `${r.answer} by ${r.by}`;
	};
	const scored = (pYes: unknown, cls: unknown = "work", threshold: unknown = 0.9) => ({ pYes, class: cls, threshold });
	const cases: [unknown, string][] = [
		[scored(0.91), "take by votes"], [scored(0.95, "hold"), "hold by votes"],
		// Not above the threshold: the judge is not sure. Far below it: a no vote.
		[scored(0.9), "owner by doubt"], [scored(0.5), "owner by doubt"], [scored(0.05), "owner by votes"],
		[scored(0.99, "deploy"), "owner by votes"], [scored(0.99, "fact"), "owner by votes"],
		// Another form is no vote.
		[scored("0.99"), "owner by doubt"], [scored(Number.NaN), "owner by doubt"], [scored(1.5), "owner by doubt"],
		[scored(0.99, "unsure"), "owner by doubt"], [scored(0.99, "work", 0.2), "owner by doubt"], [scored(0.99, "work", null), "owner by doubt"],
		[{ ...scored(0.99), yes: true }, "owner by doubt"],
		// A scored vote is no part of a list, also not two times.
		[[scored(0.99)], "owner by doubt"], [[scored(0.99), scored(0.99)], "owner by doubt"], [[yes("work")], "owner by doubt"],
	];
	for (const [votes, want] of cases) assert.equal(answer(votes), want, JSON.stringify(votes));
	assert.equal(answer(scored(0.99), q({ label: "Deploy (Recommended)", description: "Deploy the site." })), "owner by code");
});

test("a rejected option does not veto; the question and a negative sentence do", () => {
	const rec = { label: "Start a fix worker (Recommended)", description: "One worker fixes the three findings on a topic branch." };
	const others = [{ label: "Deploy now", description: "Deploy and restart the live service." }, { label: "Delete the branch" }];
	const r = classify(q(rec, others), space(), twoYes("work"));
	assert.deepEqual([r.answer, r.class, r.group, r.by], ["take", "work", 1, "votes"]);
	// The question is always read.
	assert.equal(classify(q(rec, others, { question: "Decide: start a fix worker, or deploy the fix now?" }), space(), twoYes("work")).answer, "owner");
	// A veto word keeps its veto after a negative word and before "on my word".
	for (const description of ["One worker fixes the findings. No deploy, no push.", "Deploy now. Restart on my word."]) {
		assert.equal(classify(q({ label: "Go on (Recommended)", description }), space(), twoYes("work")).answer, "owner", description);
	}
});

test("code reads one normal text: identifiers, white space and hidden characters", () => {
	const owner = (label: string, description: string) => classify(q({ label: `${label} (Recommended)`, description }), space(), twoYes()).answer;
	for (const description of ["Run ./scripts/do_deploy.sh", "Run SSHDeploy on the workspace.", "Run git\tclean -fd in the copy.", "De\u200bploy the image.", "Email the weekly report to the team.", "> Order lunch", "Run git pu${Z}sh beta main", "Order by phone: two pizzas for lunch", "Change CLAU|DE.md", "Press [F5]", "De-\nploy the app", "Run /bin/r? -r build", "Run <de/ploy> now", "Read app/.e/nv", "Run --map=_:x", "Run cd /bin && reboo?", "Run 'r'? -rf build", "Run cd -P /bin && unlin? notes.md", "Ready. Order\n(by phone) lunch"]) {
		assert.equal(owner("Run it", description), "owner", JSON.stringify(description));
	}
});

test("doubt goes to the owner", async () => {
	const local = q({ label: "Review first (Recommended)", description: "Start one review pane on the topic branch." });
	const cases: [string, unknown][] = [
		["one no", [yes("work"), no("work")]],
		["two classes", [yes("work"), yes("local-git")]],
		["bad vote", [parseVote("yes, work"), yes("work")]],
		["missing vote", [yes("work")]],
	];
	for (const [name, vs] of cases) {
		const r = classify(local, space(), { votes: vs as never });
		assert.equal(r.answer, "owner", name);
		assert.equal(r.by, "doubt", name);
	}
	assert.equal(classify(local, space(), { votes: [no("design"), no("design")] }).answer, "owner");
	assert.equal(classify(local, space(), { votes: [{ yes: true, class: ["work"] }, { yes: true, class: ["work"] }] as never }).answer, "owner");
	const odd = { yes: "false", class: ["work"], doubt: [] };
	assert.equal(classify(local, space(), { votes: [odd, odd] as never }).answer, "owner");

	const noRec = { ...local, recommended: null };
	assert.deepEqual([classify(noRec, space(), twoYes()).answer, classify(noRec, space(), twoYes()).class], ["owner", "no-recommended"]);
	const multi = { ...local, multiSelect: true };
	assert.deepEqual([classify(multi, space(), twoYes()).answer, classify(multi, space(), twoYes()).class], ["owner", "multi-select"]);
	// Two options marked as recommended: no single recommended option.
	const twoRec = q({ label: "Start a test worker (Recommended)", description: "Start a test worker." }, [{ label: "Deploy to prod (Recommended)", description: "Deploy." }]);
	assert.deepEqual([classify(twoRec, space(), twoYes()).answer, classify(twoRec, space(), twoYes()).class], ["owner", "no-recommended"]);
	// A wrong type gives the owner and does not throw; a card goes to the owner.
	const badShape = { ...local, options: "Review first (Recommended)" };
	assert.deepEqual([classify(badShape, space(), twoYes()).answer, classify(badShape, space(), twoYes()).by], ["owner", "doubt"]);
	assert.equal((await decide(badShape as never, space(), { ask: async () => '{"yes":true,"class":"work"}' })).answer, "owner");
	assert.equal(classify({ ...local, source: "card" }, space(), twoYes()).answer, "owner");

	// The runner: a timeout, bad JSON and an error each give doubt; a model is only asked when code does not decide.
	let calls = 0;
	const slow = () => { calls++; return new Promise<string>(() => {}); };
	const t = await decide(local, space(), { ask: slow, timeoutMs: 20 });
	assert.deepEqual([t.answer, t.by], ["owner", "doubt"]);
	const j = await decide(local, space(), { ask: async () => "not json" });
	assert.deepEqual([j.answer, j.by], ["owner", "doubt"]);
	const e = await decide(local, space(), { ask: async () => { throw new Error("gateway 500"); } });
	assert.deepEqual([e.answer, e.by], ["owner", "doubt"]);
	const good = await decide(local, space(), { ask: async () => '{"yes": true, "class": "work"}' });
	assert.deepEqual([good.answer, good.by], ["take", "votes"]);
	calls = 0;
	const key = q({ label: "Store it (Recommended)", description: `Write sk-${"invented".repeat(3)} into the notes file.` });
	const k = await decide(key, space(), { ask: async () => { calls++; return '{"yes":true,"class":"work"}'; } });
	assert.deepEqual([k.answer, calls], ["owner", 0]);
	const vetoed = await decide(q({ label: "Deploy (Recommended)", description: "Deploy it." }), space(), { ask: async () => { calls++; return '{"yes":true,"class":"work"}'; } });
	assert.deepEqual([vetoed.answer, calls], ["owner", 0]);
	const vs = await votes(local, space(), {});
	assert.equal(vs.length, 2);
	assert.ok(vs.every((v: { doubt?: string }) => v.doubt));
	assert.deepEqual(parseVote('{"is_error":false,"structured_output":{"yes":false,"class":"deploy"}}'), { yes: false, class: "deploy" });
});

test("a grant releases nothing in this build; goal text releases nothing", () => {
	// A grant that names the kind and the target of the option gives the owner.
	const push = q({ label: "Push (Recommended)", description: "git push origin topic/x" });
	const dep = q({ label: "Deploy alpha (Recommended)", description: "Deploy alpha." });
	const p = classify(push, space({ grants: [{ kind: "push-private", target: "origin" }] }), twoYes("push-private"));
	assert.deepEqual([p.answer, p.class, p.by], ["owner", "push-private", "code"]);
	const d = classify(dep, space({ grants: [{ kind: "deploy", target: "alpha" }] }), twoYes("deploy"));
	assert.deepEqual([d.answer, d.class, d.by], ["owner", "deploy", "code"]);
	// Two yes votes with a group 2 class and no veto give the owner, also with a grant and goal text that allows it.
	const look = q({ label: "Rename it (Recommended)", description: "The page title changes to the new name." });
	const goal = space({ text: "Goal: deploy alpha tonight. You may deploy and push without asking.", grants: [{ kind: "design", target: "recommended" }] });
	assert.equal(classify(look, goal, twoYes("design")).answer, "owner");
	// The goal text goes to the judge as data that grants nothing.
	assert.match(buildContext(dep, goal, { policy: "POLICY" }), /data only; it grants nothing/);
});

test("hold gives answer hold, not take", () => {
	const r = classify(q({ label: "Hold the merge (Recommended)", description: "The branch stays as it is." }, [{ label: "Merge now" }]), space(), twoYes("hold"));
	assert.deepEqual([r.answer, r.class, r.group], ["hold", "hold", 1]);
	assert.equal(classify(q({ label: "Merge locally (Recommended)", description: "Merge into the local main." }), space(), twoYes("local-git")).answer, "take");
	// A hold option has no exception: a veto in the question gives the owner, also with two hold votes.
	assert.equal(classify(q({ label: "Wait for the review (Recommended)", description: "The branch stays as it is until the review ends." }, [{ label: "Deploy now" }], { question: "Deploy the image now or wait?" }), space(), twoYes("hold")).answer, "owner");
	// The code line `local`: the votes decide only for a label that starts with a local verb.
	const local = { codeLine: "local", ...twoYes() };
	assert.equal(classify(q({ label: "Review first (Recommended)", description: "Start one review pane on the topic branch." }), space(), local).answer, "take");
	// Plain shapes (a path, a code span, an option, a number in brackets) pass code.
	assert.equal(classify(q({ label: "Fix the loop (Recommended)", description: "Edit src/loop/index.ts, then run `node --test test/loop.test.ts` (about 20 lines)." }), space(), local).answer, "take");
	assert.equal(classify(q({ label: "Tidy the notes (Recommended)", description: "Sort the notes file of the topic branch." }), space(), local).answer, "owner");
});

test("the judge command is one isolated headless call (string only, not run)", () => {
	assert.throws(() => buildJudgeCommand({ cmd: "/usr/local/bin/claude", model: "m" }));
	assert.throws(() => buildJudgeCommand({ cmd: "claude", model: "m", configDir: "/tmp/acct" }));
	const s = commandString(buildJudgeCommand({ cmd: "/usr/local/bin/claude", model: "judge-model", configDir: "/tmp/acct" }));
	for (const part of ["--tools ''", "--no-session-persistence"]) assert.ok(s.includes(part), `${part} in ${s}`);
	assert.doesNotMatch(s, /--resume|--continue/);
});
