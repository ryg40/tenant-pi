import { readClaudeOauth } from "../../shared/claude-accounts.mjs";
import { EDITION_HARNESSES, hasHarness, type Harness } from "../../src/edition.ts";
import { homedir } from "node:os";
import { join } from "node:path";

/**
 * Anthropic subscription credential discovery. Every source is local and read-only. This module never refreshes and
 * never writes a credential. A token leaves this module only as the Authorization header of the usage request.
 * Reports name the source, never the value.
 */
export type AnthropicSourceId = "claude-code" | "pi";
/**
 * The sources of this kit edition, in priority order. The Claude Code login is a source only in an edition with the
 * harness claude (src/edition.ts): the core edition reads the Pi login only, also when the settings name claude-code.
 */
export const sourceOrder = (harnesses: readonly Harness[] = EDITION_HARNESSES): readonly AnthropicSourceId[] =>
	hasHarness("claude", harnesses) ? ["claude-code", "pi"] : ["pi"];
export const SOURCE_ORDER: readonly AnthropicSourceId[] = sourceOrder();
export const SOURCE_LABELS: Record<AnthropicSourceId, string> = {
	"claude-code": "Claude Code login",
	pi: "Pi anthropic login",
};
/** Subscription plans that may cross to the footer. Any other value is dropped. */
export const ANTHROPIC_PLANS = ["free", "pro", "max", "team", "enterprise"] as const;
export type AnthropicPlan = typeof ANTHROPIC_PLANS[number];
export interface AnthropicCredential { source: AnthropicSourceId; token: string; plan?: AnthropicPlan; detail: string }
export interface DetectOptions {
	env?: NodeJS.ProcessEnv;
	home?: string;
	/** Reads and parses the Claude Code credential file. Injected so tests read no real file. */
	readClaudeFile?: (path: string) => unknown;
	/** Pi's stored credential for `anthropic`. Injected so tests and the doctor CLI need no Pi runtime. */
	readPiCredential?: () => unknown;
	/** The slot meter can ask the official client to renew an existing, inactive login. */
	onInactiveClaude?: () => void;
	sources?: readonly AnthropicSourceId[];
	now?: number;
}

/** A bearer value must be printable ASCII with no space, so it cannot break out of the header. */
const TOKEN = /^[\x21-\x7e]{16,4096}$/;
const isToken = (value: unknown): value is string => typeof value === "string" && TOKEN.test(value);
const future = (value: unknown, now: number): boolean => typeof value === "number" && Number.isFinite(value) && value > now;

export function normalizePlan(value: unknown): AnthropicPlan | undefined {
	const plan = typeof value === "string" ? value.toLowerCase() : undefined;
	return (ANTHROPIC_PLANS as readonly string[]).includes(plan ?? "") ? plan as AnthropicPlan : undefined;
}
/** `CLAUDE_CONFIG_DIR` replaces `<home>/.claude` when it is set. */
export function claudeCredentialsPath(env: NodeJS.ProcessEnv = process.env, home = homedir()): string {
	return join(env.CLAUDE_CONFIG_DIR || join(home, ".claude"), ".credentials.json");
}
function record(value: unknown): Record<string, unknown> | undefined {
	return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
}

/** Only the injected reader bypasses the shared store. It never touches a real Keychain. */
export function claudeOauth(options: DetectOptions) {
	if (!options.readClaudeFile) return readClaudeOauth(options.env, options.home);
	try {
		const path = claudeCredentialsPath(options.env ?? process.env, options.home ?? homedir());
		return record(record(options.readClaudeFile(path))?.claudeAiOauth);
	} catch { return undefined; }
}

function claudeCodeSource(options: DetectOptions, now: number): AnthropicCredential[] {
	const oauth = claudeOauth(options);
	if (!oauth) return [];
	if (!isToken(oauth.accessToken) || !future(oauth.expiresAt, now)) {
		options.onInactiveClaude?.();
		return [];
	}
	return [{ source: "claude-code", token: oauth.accessToken, plan: normalizePlan(oauth.subscriptionType), detail: options.readClaudeFile || process.platform !== "darwin" ? ".credentials.json claudeAiOauth" : "claudeAiOauth" }];
}
/** Only an OAuth login has a subscription quota. An API-key credential is absent here. */
function piSource(options: DetectOptions, now: number): AnthropicCredential[] {
	let credential: Record<string, unknown> | undefined;
	try { credential = record(options.readPiCredential?.()); } catch { return []; }
	if (!credential || credential.type !== "oauth" || !isToken(credential.access) || !future(credential.expires, now)) return [];
	return [{ source: "pi", token: credential.access, detail: "auth.json anthropic" }];
}

/** Every active credential in priority order, de-duplicated by token. A token past its expiry is absent. */
export function detectAnthropicCredentials(options: DetectOptions = {}): AnthropicCredential[] {
	const sources = options.sources ?? SOURCE_ORDER, now = options.now ?? Date.now();
	const found: AnthropicCredential[] = [];
	for (const source of SOURCE_ORDER) {
		if (!sources.includes(source)) continue;
		found.push(...(source === "claude-code" ? claudeCodeSource(options, now) : piSource(options, now)));
	}
	const seen = new Set<string>();
	return found.filter(c => !seen.has(c.token) && Boolean(seen.add(c.token)));
}
