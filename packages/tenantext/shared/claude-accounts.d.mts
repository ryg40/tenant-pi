export type Slot = "1" | "2" | "3";
export const SLOTS: readonly Slot[];
export class AccountError extends Error {}
export interface Login { oauth?: Record<string, unknown>; account?: Record<string, unknown> }
export interface SlotSource { slot: Slot; active: boolean; configDir: string; accountKey?: string; keychain?: boolean }
export interface Options { env?: NodeJS.ProcessEnv; home?: string; now?: number }
export function accountsRoot(env?: NodeJS.ProcessEnv, home?: string): string;
export function slotDir(root: string, slot: string): string;
export function liveDir(env?: NodeJS.ProcessEnv, home?: string): string;
export function liveClaudeJson(env?: NodeJS.ProcessEnv, home?: string): string;
export function isSlot(value: unknown): value is Slot;
export function isSlotOwnEntry(entry: string): boolean;
export function slotOfDir(dir: string, root: string): Slot | undefined;
export function writeAtomic(path: string, value: unknown): void;
export function readState(root: string): { active: Slot; switchedAt: number } | undefined;
export function storeExists(root: string): boolean;
export function readClaudeOauth(env?: NodeJS.ProcessEnv, home?: string): Login["oauth"];
export function readLogin(credentialsPath: string, claudeJsonPath: string, read?: (path: string) => unknown): Login;
export function slotLogin(root: string, slot: string, read?: (path: string) => unknown): Login;
export function liveLogin(env?: NodeJS.ProcessEnv, home?: string, read?: (path: string) => unknown): Login;
export function accountKey(uuid: unknown): string | undefined;
export function sameAccount(a: Login, b: Login): boolean;
export function slotOfLive(root: string, env?: NodeJS.ProcessEnv, home?: string, read?: (path: string) => unknown): Slot | undefined;
export function slotSources(root: string, env?: NodeJS.ProcessEnv, home?: string, read?: (path: string) => unknown): SlotSource[] | undefined;
export function adopt(slot: string, options?: Options): { slot: Slot };
export function use(slot: string, options?: Options): { slot: Slot; previous?: Slot; changed: boolean };
export function login(slot: string, options?: Options & { claude?: string; run?: (...args: never[]) => { status: number | null; error?: Error } }): { slot: Slot; status: number };
export interface SlotStatus { slot: Slot; active: boolean; login: boolean; plan?: string; token: "none" | "valid" | "expired"; expiresAt?: number; unshared: string[]; email?: string }
export function status(options?: Options & { email?: boolean }): { store: boolean; stateActive?: Slot; liveSaved: boolean; slots: SlotStatus[]; recovery?: string };
export function tokenExpired(oauth: unknown, now: number): boolean;
export const DEFAULT_POLL_SECONDS: number;
export const READING_GRACE_MS: number;
export function readingLifetimeMs(pollMs: number): number;
export function freshReading(at: unknown, now: number, pollMs: number): boolean;
export function loginExpiredMark(oauth: unknown, readingAt: unknown, now: number, pollMs: number): boolean;
