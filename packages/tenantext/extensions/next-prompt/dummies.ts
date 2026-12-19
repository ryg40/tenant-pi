import { execFile } from "node:child_process";
import { closeSync, constants, fstatSync, openSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";

/**
 * Read-only mirrors of two rules of `skills/coordinator-skills/dummies/scripts/state.py`:
 * the state file and the Herdr role. Nothing here changes the state.
 */

const HARNESSES = ["claude", "pi", "agy"];
const RECORDS = ["autostart", "created"];
// The shared values of each harness, as SHARED of state.py: the allowed words, the default of an absent key first.
const SHARED: Record<string, readonly string[]> = { log: ["on", "off"], format: ["compact", "detailed"] };
const ROLES = ["coordinator", "researcher", "scout", "worker", "reviewer"];

export type DummiesFormat = "compact" | "detailed";

/** `dummies-skill/state.json` in an absolute `XDG_CONFIG_HOME`, else in `~/.config`. */
export function statePath(env: NodeJS.ProcessEnv = process.env, home = homedir()): string {
  const base = env.XDG_CONFIG_HOME && isAbsolute(env.XDG_CONFIG_HOME) ? env.XDG_CONFIG_HOME : join(home, ".config");
  return join(base, "dummies-skill", "state.json");
}

/** The content of a valid state file, or undefined for an absent, invalid or linked file. The rules of `load_state`. */
function readState(path: string): Record<string, unknown> | undefined {
  try {
    const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    let data: unknown;
    try {
      if (!fstatSync(fd).isFile()) return undefined;
      data = JSON.parse(readFileSync(fd, "utf8"));
    } finally { closeSync(fd); }
    if (!data || typeof data !== "object" || Array.isArray(data)) return undefined;
    const record = data as Record<string, unknown>;
    // As state.py: an absent key has the default, and a JSON null is not valid.
    if (HARNESSES.some(one => record[one] !== undefined && record[one] !== "on" && record[one] !== "off")) return undefined;
    for (const key of RECORDS) {
      const files = record[key] === undefined ? {} : record[key];
      if (!files || typeof files !== "object" || Array.isArray(files)) return undefined;
      if (!Object.values(files).every(value => Array.isArray(value) && value.every(one => typeof one === "string"))) return undefined;
    }
    if (Object.entries(SHARED).some(([key, words]) => record[key] !== undefined && !words.includes(record[key] as string))) return undefined;
    return record;
  } catch {
    return undefined;
  }
}

/** True only when the state file is valid and the named harness value is `on`. An absent, invalid or linked file counts as off. */
export function dummiesOn(path = statePath(), harness: "pi" | "claude" | "agy" = "pi"): boolean {
  return readState(path)?.[harness] === "on";
}

/** The shared report format: `compact` for an absent key or file. An invalid or linked file counts as off, with the default. */
export function dummiesFormat(path = statePath()): DummiesFormat {
  return readState(path)?.format === "detailed" ? "detailed" : "compact";
}

/** The role in a Herdr agent name of the form `<project>-<role>-<n>`, or undefined. */
export function roleOfName(name: unknown): string | undefined {
  return new RegExp(`-(${ROLES.join("|")})-[0-9]+$`).exec(String(name ?? ""))?.[1];
}

/**
 * The Herdr role of this pane: a role name, "unknown" when the pane has a Herdr record with no role,
 * or undefined outside Herdr or when the lookup fails. It runs the local `herdr agent get` command, as state.py does.
 */
export function herdrRole(env: NodeJS.ProcessEnv = process.env): Promise<string | undefined> {
  const pane = env.HERDR_PANE_ID;
  if (env.HERDR_ENV !== "1" || !pane) return Promise.resolve(undefined);
  return new Promise(resolve => {
    execFile("herdr", ["agent", "get", pane], { timeout: 10_000 }, (error, stdout) => {
      if (error) { resolve(undefined); return; }
      try {
        const agent = JSON.parse(stdout)?.result?.agent;
        resolve(agent && typeof agent === "object" ? roleOfName(agent.name) ?? "unknown" : undefined);
      } catch { resolve(undefined); }
    });
  });
}
