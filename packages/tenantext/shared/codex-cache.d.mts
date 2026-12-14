import type { CodexStatusSnapshot } from "../extensions/codex-accounts/status.ts";
import type { CodexAccountConfig, CodexAccountsSettings } from "../extensions/codex-accounts/settings.ts";

export const CACHED_LIMITS_MS: number;
export interface CodexCollection { startedAt: number; hidden: string[]; credentialErrors: string[]; removed?: string[] }
export interface CodexReading { snapshot: CodexStatusSnapshot; goodAt: Record<string, number>; startedAt?: number; starts?: Record<string, number> }
interface Cache { key: string; isDefault: boolean; name: string }
export function codexCache(profile: string, home: string): Cache;
interface Sources { present: CodexAccountConfig[]; held: string[]; startedAt: number }
export function codexSource(account: CodexAccountConfig, profile: string, noLogin?: (file: string) => boolean): boolean | undefined;
export function codexSources(settings: CodexAccountsSettings, profile: string, noLogin: (file: string) => boolean,
	cache: Cache, writable: boolean): Sources & { stored?: Partial<CodexReading> & { attemptAt?: number } };
export function visibleCodexReading(snapshot: CodexStatusSnapshot, goodAt: Record<string, number>, now: number): CodexStatusSnapshot;
export function sharePiReading(profile: string, snapshot: CodexStatusSnapshot | undefined, collection: CodexCollection | { startedAt: number; polling: string[] }): CodexReading | undefined;
export function refreshCodexReading(cache: Cache, settings: CodexAccountsSettings, pollMs: number,
	loadStatus: () => Promise<typeof import("../extensions/codex-accounts/status.ts")>, sources?: Sources): Promise<void>;
