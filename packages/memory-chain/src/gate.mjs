// The gate of the shadow trial: one yes-or-no question to the decider for one prompt, "must an agent search
// the owner's memory before it answers this prompt?". It only measures. The shadow run writes the answer into
// its record line; nothing starts or skips a search on it, and no prompt changes. It never throws.
// No key, a decider that is down, slow or busy, and an error answer give no probability and a fallback reason.
import { askNoul, deciderLimits, stripPrivacyTokens } from "./decider-rank.mjs";

/** The wording W3 of the research: the best of three wordings on 46 prompts. */
export const GATE_INSTRUCTIONS = "Must an agent search the owner's memory of earlier work, decisions, preferences, hosts, projects and tools before it answers this prompt? Say no when general knowledge, a calculation, new code or the files of the working folder answer it.";

/**
 * The limits of one gate call: 150 ms for each health attempt (one retry after a timeout) and 400 ms for the
 * question, so 700 ms at most. A caller value can only make a limit shorter. The prompt keeps its last
 * 2,000 characters: the decider answers HTTP 500 at about 20,000, and its time grows with the length.
 */
export const GATE_LIMITS = Object.freeze({ healthTimeoutMs: 150, questionTimeoutMs: 400, maxPromptChars: 2000 });

/**
 * The text that goes to the decider: the bare prompt without privacy placeholders, cut to its last
 * `maxPromptChars` characters. The removal comes first, so a cut never leaves a part of a placeholder.
 */
export function gatePrompt(prompt) {
	const text = typeof prompt === "string" ? stripPrivacyTokens(prompt) : "";
	return text.slice(-GATE_LIMITS.maxPromptChars);
}

/**
 * Ask the gate for one prompt. Resolves the `gate` part of a record line: `{ p, ms }` with the probability of
 * yes (4 decimals), or `{ ms, fallback }` with the fallback reason and no probability.
 * `decider` takes the options of `askNoul` (`baseUrl`, `apiKey`, shorter limits); the key comes from
 * the shared key file, then `DECISION_API_KEY` of `env` otherwise.
 * @param {string} prompt the bare user prompt, with no task wrapper text
 * @param {{decider?: object, env?: Record<string, string|undefined>}} [options]
 */
export async function askGate(prompt, { decider = {}, env = process.env } = {}) {
	const started = performance.now();
	let answer;
	try {
		const asked = deciderLimits(decider);
		answer = await askNoul(gatePrompt(prompt), GATE_INSTRUCTIONS, {
			env,
			...decider,
			healthTimeoutMs: Math.min(asked.healthTimeoutMs, GATE_LIMITS.healthTimeoutMs),
			questionTimeoutMs: Math.min(asked.questionTimeoutMs, GATE_LIMITS.questionTimeoutMs),
		});
	} catch {
		answer = { p: null, reason: "decider error" };
	}
	const ms = Math.round(performance.now() - started);
	return answer.p === null ? { ms, fallback: answer.reason } : { p: Math.round(answer.p * 10000) / 10000, ms };
}
