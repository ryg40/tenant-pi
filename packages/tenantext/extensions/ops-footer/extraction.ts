import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtractionAlarm } from "./types.ts";

/** One reading of the state file serves the footer for this long. */
export const EXTRACTION_CACHE_MS = 60_000;
/** The check runs each hour. A state older than two runs and a margin says nothing about now. */
export const EXTRACTION_STALE_MS = 2.5 * 60 * 60_000;

/** The state file of `packages/memory-chain/scripts/extraction-alarm.mjs`. */
export const extractionFile = (env: NodeJS.ProcessEnv = process.env): string =>
  join(env.XDG_STATE_HOME || join(env.HOME || homedir(), ".local/state"), "tenant-pi", "memory-chain", "extraction-alarm.json");

/**
 * The alarm of the last hourly check, or `undefined` when all is well or the check is not installed (no file).
 * A check that could not read the store, a broken file and a state that is old or from the future are signs too: the alarm itself does not work then.
 */
export function extractionAlarm(now = Date.now(), file = extractionFile()): ExtractionAlarm | undefined {
  let text: string;
  try { text = readFileSync(file, "utf8"); } catch (error) {
    return (error as { code?: string }).code === "ENOENT" ? undefined : { kind: "no-check" };
  }
  let state: { checkedAt?: unknown; alarm?: unknown; rate?: unknown; streak?: unknown; failing?: unknown; waiting?: unknown; paused?: unknown } | null = null;
  try { state = JSON.parse(text); } catch { /* not JSON */ }
  const age = now - Date.parse(String(state?.checkedAt));
  if (typeof state?.alarm !== "boolean" || typeof state.rate !== "number" || typeof state.streak !== "number" || !(Math.abs(age) <= EXTRACTION_STALE_MS)) return { kind: "no-check" };
  if (!state.alarm) return undefined;
  // A state without `failing` comes from a check that knew failures only.
  if (state.failing !== false) return { kind: "failing", percent: Math.round(state.rate * 1000) / 10, streak: state.streak };
  return typeof state.waiting === "number" ? { kind: "waiting", archives: state.waiting, paused: Number(state.paused) > 0 } : { kind: "no-check" };
}
