/**
 * The goal row: `◎ /goal active (1h)`, the state of an open goal and the time since the owner set it. This extension
 * and a status line script show the goal row in this one format. The time is the largest whole unit: `<1m`, `12m`,
 * `1h`, `2d`. A time that is not known gives no time part. This file imports nothing, so that a status line script
 * can load it on each run.
 */
export function goalLine(state: "active" | "paused", since: string | number | null | undefined, now = Date.now()): string {
  const at = typeof since === "string" ? Date.parse(since) : since ?? Number.NaN;
  if (!Number.isFinite(at)) return `◎ /goal ${state}`;
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  const age = minutes < 1 ? "<1m" : minutes < 60 ? `${minutes}m` : minutes < 1440 ? `${Math.floor(minutes / 60)}h` : `${Math.floor(minutes / 1440)}d`;
  return `◎ /goal ${state} (${age})`;
}
