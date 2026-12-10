import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";
import { ink, palette, segmentBar, type Segment } from "../context-meter/bar.ts";
import type { Aggregate, BenchSession, LiveDecode, Speed } from "./stats.ts";

const LABEL = 16;
const VALUE = 28;
const MIN_BAR = 4;

const rate = (tps: number): string => tps < 100 ? tps.toFixed(1) : Math.round(tps).toString();
const pad = (text: string, width: number): string => text + " ".repeat(Math.max(0, width - visibleWidth(text)));
const sources = (agg: Aggregate): string => agg.sources.join("+");

function bar(width: number, color: boolean, parts: { fraction: number; bg: string }[]): string {
  const segments: Segment[] = [];
  let used = 0;
  for (const part of parts) {
    const cells = Math.max(0, Math.min(width - used, Math.round(Math.max(0, Math.min(1, part.fraction)) * width) - used));
    segments.push({ cells, forms: [], bg: part.bg });
    used += cells;
  }
  segments.push({ cells: width - used, forms: [], bg: palette.free, fg: ink.muted, free: true });
  return segmentBar({ width, color, segments });
}

function row(width: number, color: boolean, label: string, value: string, parts?: { fraction: number; bg: string }[]): string {
  const barWidth = width - LABEL - VALUE - 2;
  if (!parts || barWidth < MIN_BAR) return truncateToWidth(`${pad(label, LABEL)}${value}`, width, "");
  return truncateToWidth(`${pad(label, LABEL)}${bar(barWidth, color, parts)}  ${pad(value, VALUE)}`, width, "");
}

/** Full scale of a speed bar: the session maximum of that speed. */
const single = (s: Speed | undefined, scale: number | undefined) => s && scale ? [{ fraction: s.tps / scale, bg: palette.assistant }] : [];
const pair = (agg: Aggregate | undefined) => agg ? [{ fraction: agg.avg / agg.max, bg: palette.assistant }, { fraction: 1, bg: palette.sys }] : [];

/** The decode row of the request that streams now: a client count, marked `live`, never `srv`. */
function liveText(live: LiveDecode): string {
  // The mark comes first, so a narrow terminal that cuts the line keeps it.
  return live.tps === undefined ? `live ${live.tokens} tok` : `live ${rate(live.tps)} tok/s, ${live.tokens} tok`;
}

/**
 * The bench-meter widget lines. Pure: the caller passes the time. While a request streams, `live` replaces the
 * decode row of the last request; the other rows keep the finished requests.
 */
export function renderBench(session: BenchSession, width: number, nowMs: number, color = true, live?: LiveDecode): string[] {
  if (width <= 0) return [];
  const last = session.last;
  const decode = session.decode, prefill = session.prefill;
  const speedText = (s: Speed | undefined) => s ? `${rate(s.tps)} tok/s ${s.source}` : "n/a";
  const aggText = (a: Aggregate | undefined) => a ? `${rate(a.max)} / ${rate(a.avg)} tok/s ${sources(a)}` : "n/a";
  const run = session.runSeconds(nowMs);
  const runText = run === undefined ? "n/a" : `${run.toFixed(1)} s, ${session.samples.length} req${session.active ? ", live" : ""}`;
  return [
    live
      ? row(width, color, "decode", liveText(live), live.tps === undefined ? [] : [{ fraction: live.tps / Math.max(live.tps, decode?.max ?? 0), bg: palette.assistant }])
      : row(width, color, "decode", speedText(last?.decode), single(last?.decode, decode?.max)),
    row(width, color, "prefill", speedText(last?.prefill), single(last?.prefill, prefill?.max)),
    row(width, color, "draft accept", last?.draft ? `${last.draft.percent.toFixed(1)}% srv` : "n/a",
      last?.draft ? [{ fraction: last.draft.percent / 100, bg: palette.prompt }] : []),
    row(width, color, "decode max/avg", aggText(decode), pair(decode)),
    row(width, color, "prefill max/avg", aggText(prefill), pair(prefill)),
    row(width, color, "run time", runText),
  ];
}
