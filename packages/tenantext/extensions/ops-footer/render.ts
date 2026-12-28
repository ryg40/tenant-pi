import { contextBar, freeBase, ink, segmentBar, type TextPart } from "../context-meter/bar.ts";
import type { ContextState } from "../context-meter/snapshot.ts";
import { currentGoogle, freshness, safeText } from "./adapters.ts";
import { plainPaint, type Paint } from "./paint.ts";
import { hasHarness } from "../../src/edition.ts";
import type { Settings } from "./settings.ts";
import type { ContextService, DashboardSnapshot, IntegrationSnapshot, StatusSnapshot } from "./types.ts";
import { periodState } from "../../src/period-end.ts";
import { accountFamily, buildView, formatDay, formatLocalTime, formatRelative, formatWhen, isCodexLabel, memoryGroups, type Alert, type QuotaView, type View } from "./view.ts";
import { fit, hyperlink, join as joinParts, justify, pick, quotaChip, width as visibleWidth, type Candidate } from "./widgets.ts";

export { fit } from "./widgets.ts";
export type { Paint } from "./paint.ts";
/** An unchanged alert paints in the muted variant after this long. Glyph and word stay. */
export const ALERT_DECAY_MS = 10 * 60 * 1000;
export type Aged = (key: string) => boolean;
export const never: Aged = () => false;
export const unknownContext: ContextState = { used: undefined, window: undefined, percent: undefined, stage: "UNKNOWN", system: undefined, systemWarning: false, weights: undefined, thresholds: { prepare: 60, transition: 75, critical: 90 }, guidance: "" };

export const paintAlert = (paint: Paint, alert: Alert, aged: Aged, text = alert.text): string => paint.fg(aged(alert.key) ? "muted" : alert.kind, text);

/** Row 1: the shared bar with totals and the stage word right-aligned inside it. The word, not only the color, carries the stage. */
export function contextRow(ctx: ContextState, view: View, width: number, paint: Paint, failed: boolean): string {
  if (failed) return segmentBar({ width, color: paint.color, segments: [{ cells: width, forms: ["context error", "ctx error", "!"], bg: freeBase.CRIT, fg: ink.light, free: true, fill: "·" }] });
  const c = view.context;
  const stageInk = c.kind === "error" ? ink.error : c.kind === "warning" ? ink.warning : ink.accent;
  const stage: TextPart[] = c.stage ? [{ text: c.stage, fg: stageInk, bold: true }, { text: " " }] : [];
  const totals: TextPart[] = c.totals ? [{ text: c.totals, fg: ink.light }, { text: " " }] : [];
  const pct: TextPart = { text: c.percent, fg: c.stage ? stageInk : ink.light, bold: Boolean(c.stage) };
  const sys: TextPart[] = c.sys ? [{ text: " · " }, { text: c.sys, fg: ink.error, bold: true }] : [];
  const candidates: TextPart[][] = width >= 40 ? [[...stage, ...totals, pct, ...sys], [...stage, ...totals, pct], [...stage, pct], [pct]] : [[...stage, pct], [pct]];
  return contextBar(ctx, width, { color: paint.color, rightText: candidates });
}
/**
 * Quota chip groups from verbose to terse: full account names with resets, full names, short names, only the low windows, then bare alerts.
 * A reset shows only its relative time (`↺ 1d 3h`), never its date. `/ops-footer report` keeps the full reset times.
 * Accounts stay in identity order at every level.
 * A stacked row adds the saved period end of its own account. It is optional and never an alert: it drops before any relative reset.
 */
export function quotaCandidates(quota: QuotaView, paint: Paint, aged: Aged, now: number, stacked = false, padResets = stacked, joined = false, padChips = false): { candidates: (QuotaCandidate | undefined)[]; compact?: QuotaCandidate; alert: boolean } {
  const alert = quota.alerts.length > 0;
  // The alert keys that a form of the account shows: the account error, else the alert of each window that it shows.
  const keys = (a: QuotaView["accounts"][number]) => a.alert ? [a.alert.key] : a.login === false ? [] : a.windows.flatMap(w => w.alert ? [w.alert.key] : []);
  // The first account of a stacked row pads a relative reset before a later chip, so the next chips line up in a column across rows.
  const reset = (at: number | undefined, level: ResetForm, pad: boolean) => {
    if (level === "none") return "";
    if (at === undefined) return pad ? " ".repeat(RESET_WIDTH + 1) : "";
    const relative = `↺ ${formatRelative(at - now)}`;
    const text = pad ? relative.padEnd(RESET_WIDTH) : relative;
    return " " + paint.fg("dim", text);
  };
  // The qualifier always stays with the date: a cached period end is never a billing date, and a past one is never upcoming.
  const period = (a: QuotaView["accounts"][number], form: PeriodForm) => {
    if (!a.period || form === "none") return undefined;
    const day = formatDay(a.period.endsAt, quota.timeZone);
    // `joined`: the account shares its row with another account. The date is short (`end 10-05`); a stale or past date keeps its word.
    if (joined) return paint.fg("muted", `end ${day.slice(5)}${a.period.state === "cached" ? "" : ` (${a.period.state})`}`);
    const qualifier = a.period.state === "cached" ? "cached" : `cached, ${a.period.state}`;
    return paint.fg("muted", `${form === "full" ? "period end" : "end"} ${day} (${qualifier})`);
  };
  // The note of an account (the source of the OpenRouter money left) goes with the period end: optional, never an alert, dropped before a relative reset.
  const note = (a: QuotaView["accounts"][number], form: PeriodForm) => a.note && form !== "none" ? paint.fg("muted", form === "full" ? a.note.full : a.note.short) : undefined;
  const account = (a: QuotaView["accounts"][number], short: boolean, chip: number, low: ResetForm, normal: ResetForm, onlyLow: boolean) => {
    const name = paint.fg("muted", short ? a.short : a.label);
    if (a.alert) return `${name} ${paintAlert(paint, a.alert, aged, "✗ error")}`;
    // A configured account with no login: dim text, never an alert. The low-only level drops it.
    if (a.login === false) return onlyLow ? undefined : `${name} ${paint.fg("dim", NO_LOGIN)}`;
    if (a.state === "unknown" && a.label.trim() === "Google") return onlyLow ? undefined : `${name} ${paint.fg("dim", "unknown")}`;
    const windows = a.windows.filter(w => !onlyLow || w.alert);
    // An expired login keeps its last chips, then a dim mark. With no chips the mark stands alone, as `no login` does.
    const expired = a.expired ? paint.fg("dim", LOGIN_EXPIRED) : undefined;
    if (!windows.length) return expired && !onlyLow ? `${name} ${expired}` : undefined;
    // `padChips`: without color a chip before a later chip pads to the cells of the color chip, so a glyph moves no later chip.
    const padded = (text: string, i: number) => padChips && !paint.color && i < windows.length - 1 ? text.padEnd(chip) : text;
    const chips = windows.map((w, i) => padded(quotaChip(w, paint, { width: chip, aged: w.alert ? aged(w.alert.key) : false }), i) + reset(w.resetsAt, w.alert ? low : normal, padResets && i < windows.length - 1));
    return joinParts([`${name} ${chips.join(" ")}`, expired], " ");
  };
  const tail = (route: boolean) => [route && quota.route ? (quota.route.alert ? paintAlert(paint, quota.route.alert, aged) : paint.fg(quota.route.kind, quota.route.text)) : undefined, quota.stale ? paint.fg("dim", "stale") : undefined,
    quota.more ? paint.fg("dim", `+${quota.more}`) : undefined];
  const level = (short: boolean, chip: number, low: ResetForm, normal: ResetForm, onlyLow: boolean, route: boolean, minWidth = 0, form: PeriodForm = "none"): QuotaCandidate | undefined => {
    const shown = quota.accounts.flatMap(a => { const text = account(a, short, chip, low, normal, onlyLow); return text ? [{ a, text: joinParts([text, period(a, form), note(a, form)], "  ") }] : []; });
    if (!shown.length) return undefined;
    // Every level that names its accounts shows each alert window: the low-only level drops only the quiet windows.
    const alerts = [...shown.flatMap(({ a }) => keys(a)), ...(route && quota.route?.alert ? [quota.route.alert.key] : [])];
    // A stacked row holds one account, so reset times fit without the wide-terminal minimum.
    return { text: joinParts([...shown.map(s => s.text), ...tail(route)], "  "), minWidth: stacked ? 0 : minWidth, alerts, more: Boolean(quota.more) };
  };
  const compact = alert ? { text: quota.alerts.map(a => paintAlert(paint, a, aged, `${a.glyph} ${a.compact}`)).join("  "), alerts: quota.alerts.map(a => a.key), more: false } : undefined;
  // Below full-chip width, keep one representative window per account in identity order. It has no route and no `+N`.
  // The account renderer of the wider levels paints it, so an aged alert chip fades here too.
  const single = quota.accounts.map(a => { const window = a.windows.find(w => w.alert) ?? a.windows[0]; return { ...a, windows: window ? [window] : [] }; });
  const narrow = { text: joinParts(single.map(a => account(a, true, 10, "none", "none", false)), "  "), alerts: single.flatMap(keys), more: false };
  const candidates = [
    // A stacked row keeps every relative reset before it drops the normal ones. The period end drops before any relative reset.
    stacked ? level(false, 10, "relative", "relative", false, true, 0, "full") : undefined, stacked ? level(false, 10, "relative", "relative", false, true, 0, "short") : undefined,
    level(false, 10, "relative", "relative", false, true, 160), level(false, 10, "relative", "none", false, true),
    level(false, 10, "none", "none", false, true), level(true, 8, "none", "none", false, false), alert ? level(true, 8, "none", "none", true, false) : undefined, narrow, compact,
  ];
  return { candidates, compact, alert };
}
/** A form of quota accounts and what it shows besides its text: the keys of its alerts, and whether it shows the `+N` count. */
export interface QuotaCandidate extends Candidate { alerts: string[]; more: boolean }
type ResetForm = "none" | "relative";
type PeriodForm = "none" | "short" | "full";
const RESET_WIDTH = "↺ 23h 59m".length;
const NO_LOGIN = "no login";
const LOGIN_EXPIRED = "login expired";
/**
 * `accounts` names the quota accounts of a row, in display order. `alerts` holds the keys of the alerts that the row shows,
 * `hidden` the keys that the fullest form of its accounts shows and this row does not. `more`: the row shows `+N`.
 */
export interface QuotaRow { text: string; alert: boolean; accounts?: string[]; memory?: boolean; alerts?: string[]; hidden?: string[]; more?: boolean }
/** The gap between two accounts on one quota row. */
const ACCOUNT_GAP = " · ";
/**
 * The family whose accounts stand one below the other, one account on each row, so that their chips line up in columns.
 * The row budget puts them on one shared row again when the stack does not fit whole.
 */
const STACKED_FAMILY = "Claude";
/** True when the stack changes the rows: two or more placed accounts of the stacked family. */
const stacks = (quota: QuotaView) => placedAccounts(quota).filter(a => accountFamily(a.label) === STACKED_FAMILY).length > 1;
const fits = (candidate: Candidate | undefined, max: number) => candidate !== undefined && (candidate.minWidth ?? 0) <= max && visibleWidth(candidate.text) <= max;
/** An account with no windows, no error and a login has nothing to show and takes no place. */
const placedAccounts = (quota: QuotaView) => quota.accounts.filter(a => a.alert || a.windows.length || a.login === false || a.expired);
/**
 * The index of the account that carries the Codex route: the routed account, else the last Codex account with a login,
 * else the last Codex account. -1 when no Codex account is in the list: the route never goes to another provider.
 */
function routeHome(quota: QuotaView, accounts: QuotaView["accounts"]): number {
  const routed = accounts.findIndex(a => quota.route?.selected === a.label.toLowerCase());
  if (routed >= 0) return routed;
  // Claude and Copilot are not Codex. A Codex account with a login is the better place for the route than a `no login` account.
  const loggedIn = accounts.map(a => isCodexLabel(a.label) && a.login !== false).lastIndexOf(true);
  return loggedIn >= 0 ? loggedIn : accounts.map(a => isCodexLabel(a.label)).lastIndexOf(true);
}
/**
 * One quota row per provider family, in identity order: all Codex accounts on one row, then the Claude accounts, then Copilot,
 * Google and Antigravity on one row (`accountFamily`), then OpenRouter. Only configured providers have accounts, so a Copilot-only machine gets one row.
 * With `stack` (the default) each Claude account has a row of its own, one below the other. Without it the Claude accounts share one row.
 * The accounts of a family share their row in identity order, ` · ` apart. Each account has the level of form that it has alone
 * on a row of that width. A family that does not fit wraps at an account boundary to a next row, so no account and no chip is cut.
 * On a row with two or more accounts the period end is short (`end 10-05`); an account alone on its row keeps the full text.
 * The first account of each row pads its label and its resets to one width, so the first chips line up in a column across rows.
 * It drops the padding before it drops a reset.
 * The route goes after the routed account, else after the last Codex account with a login, and never after another provider.
 * `stale` goes to the same account, else to the last account. `+N` ends the last row.
 * `width` can give each row its own width by the row index: the rows beside the memory stack are narrower.
 */
export function quotaRows(quota: QuotaView, width: number | ((row: number) => number), paint: Paint, aged: Aged, now: number, stack = true): QuotaRow[] {
  const widthAt = typeof width === "number" ? () => width : width;
  const accounts = placedAccounts(quota);
  const labelWidth = Math.max(...accounts.map(a => a.label.length));
  const shortWidth = Math.max(...accounts.map(a => a.short.length));
  const home = routeHome(quota, accounts);
  const gap = paint.fg("dim", ACCOUNT_GAP);
  const stackRows = stack && stacks(quota);
  // `form(joined)`: the form of the account on its row; `joined` is true when the row holds two or more accounts.
  // `full`: the alert keys that the fullest form of the account shows.
  interface Entry { label: string; alert: boolean; full: string[]; form: (joined: boolean) => QuotaCandidate }
  const rows: { family: string; entries: Entry[] }[] = [];
  const rowText = (entries: Entry[]) => entries.map(entry => entry.form(entries.length > 1).text).join(gap);
  accounts.forEach((account, index) => {
    const own = (alert: Alert) => alert.key.startsWith(`quota:${account.label}:`);
    const family = accountFamily(account.label);
    // Staleness spans every provider, so without a Codex account it goes to the last account. The route does not.
    const routeHere = index === home, tail = index === (home >= 0 ? home : accounts.length - 1);
    const route = routeHere && quota.route ? (quota.route.selected === account.label.toLowerCase() ? { ...quota.route, text: "◂ routed" } : quota.route) : undefined;
    const cache = new Map<string, ReturnType<typeof quotaCandidates>>();
    // `lead`: the form as the first account of a row, padded. `joined`: the form on a row with two or more accounts.
    const forms = (lead: boolean, joined: boolean) => {
      const key = `${lead} ${joined}`;
      const cached = cache.get(key);
      if (cached) return cached;
      const made = quotaCandidates({
        ...(quota.timeZone ? { timeZone: quota.timeZone } : {}),
        accounts: [lead ? { ...account, label: account.label.padEnd(labelWidth), short: account.short.padEnd(shortWidth) } : account],
        route, stale: tail && quota.stale,
        alerts: quota.alerts.filter(a => own(a) || (routeHere && a.key === quota.route?.alert?.key)),
        // The count of dropped accounts ends the last quota row.
        more: index === accounts.length - 1 ? quota.more : undefined,
      }, paint, aged, now, true, lead, joined, lead && stackRows && family === STACKED_FAMILY);
      cache.set(key, made);
      return made;
    };
    const alone = forms(true, false), inner = forms(false, false);
    const full = alone.candidates.find(candidate => candidate !== undefined)?.alerts ?? [];
    // The level of the account alone on a row of this width: the first level where the padded or the unpadded form fits.
    const levelAt = (max: number) => alone.candidates.findIndex((candidate, i) => fits(candidate, max) || fits(inner.candidates[i], max));
    const last = rows.at(-1);
    // An account of the stacked family starts a row of its own; as the first account of that row it pads, so its chips line up.
    if (last?.family === family && !(stack && family === STACKED_FAMILY)) {
      // Join the row of the family at the level that the account has alone on a row of this width; never at a terser level.
      const max = widthAt(rows.length - 1), level = levelAt(max);
      const entry: Entry = { label: account.label, alert: alone.alert, full, form: joined => forms(false, joined).candidates[level]! };
      if (level >= 0 && visibleWidth(rowText([...last.entries, entry])) <= max) { last.entries.push(entry); return; }
    }
    const max = widthAt(rows.length), level = levelAt(max);
    const pad = level >= 0 && fits(alone.candidates[level], max);
    // The bare alerts, cut to the row: a cut form counts as showing none of its alerts.
    const bare = alone.compact;
    const compact: QuotaCandidate | undefined = level < 0 && alone.alert && bare ? { text: fit(bare.text, max), alerts: visibleWidth(bare.text) <= max ? bare.alerts : [], more: false } : undefined;
    if (level >= 0 || compact) rows.push({ family, entries: [{ label: account.label, alert: alone.alert, full, form: joined => compact ?? forms(pad, joined).candidates[level]! }] });
  });
  return rows.map(row => {
    const shown = row.entries.map(entry => ({ entry, form: entry.form(row.entries.length > 1) }));
    return { text: rowText(row.entries), alert: row.entries.some(entry => entry.alert), accounts: row.entries.map(entry => entry.label),
      alerts: shown.flatMap(({ form }) => form.alerts), hidden: shown.flatMap(({ entry, form }) => entry.full.filter(key => !form.alerts.includes(key))),
      more: shown.some(({ form }) => form.more) };
  });
}
/** Services row: small colored groups, two spaces apart. Only present when it has content. */
export function servicesRow(view: View, width: number, paint: Paint, aged: Aged, includeMemory = true): { text: string; alert: boolean } | undefined {
  const groups = [...view.services, ...(includeMemory ? view.memory : [])];
  if (!groups.length) return undefined;
  const alert = groups.some(g => g.alert);
  const paintGroup = (g: View["services"][number], text: string) => g.alert ? paintAlert(paint, g, aged, text) : paint.fg("dim", text);
  const full = groups.map(g => paintGroup(g, g.text)).join("  ");
  const compact = groups.map(g => paintGroup(g, g.compact)).join("  ");
  const glyphs = groups.filter(g => g.glyph).map(g => paintGroup(g, g.glyph)).join(" ");
  const text = pick([full, compact, glyphs], width) ?? (alert ? fit(compact, width) : undefined);
  return text === undefined ? undefined : { text, alert };
}
/** Below 40 columns: branch, state, and alert glyphs on one row. */
export function compactRow(view: View, width: number, paint: Paint, aged: Aged): string {
  const branch = view.repo.branch ? paint.fg("muted", view.repo.branch) : undefined;
  const state = view.model.state.alert ? paintAlert(paint, view.model.state.alert, aged) : paint.fg(view.model.state.kind, view.model.state.text);
  const glyphs = [...new Set(view.alerts.filter(a => a.key !== "agent:waiting" && a.key !== "agent:failed").map(a => a.glyph))].map(g => paint.fg("warning", g)).join(" ");
  const sep = paint.fg("dim", " · ");
  return pick([joinParts([joinParts([branch, state], sep), glyphs], " "), joinParts([branch, state], sep), joinParts([state, glyphs], " "), state], width) ?? fit(state, width);
}
export function alertKeys(data: DashboardSnapshot, context: ContextService, settings: Settings, now = Date.now()): string[] {
  let ctx: ContextState;
  try { ctx = context.state(); } catch { ctx = unknownContext; }
  return buildView(data, ctx, settings, now).alerts.map(a => a.key);
}
/** Bold thinking level: `high` and `xhigh` in warning, other levels in accent. Off is hidden upstream. The most distinct element on the footer. */
export function thinkingLevel(paint: Paint, level: string): string {
  return paint.bold(paint.fg(level === "high" || level === "xhigh" ? "warning" : "accent", level));
}
/** The location row: above the editor in v3, below the model row in v4. The original right-hand agent facts stay on this row. */
export function locationRow(view: View, width: number, paint: Paint, aged: Aged, hint: boolean): string {
  const m = view.model;
  const sep = paint.fg("dim", " · ");
  const join = (parts: readonly (string | undefined)[]) => joinParts(parts, sep);
  const dim = (text?: string) => text ? paint.fg("dim", text) : undefined;
  const lefts = repoCandidates(view, paint, aged);
  const state = m.state.alert ? paintAlert(paint, m.state.alert, aged) : paint.fg(m.state.kind, m.state.text);
  const queued = m.queued ? paint.fg("accent", "queued") : undefined;
  const report = hint ? paint.fg("warning", "/ops-footer report") : undefined;
  // The next-move chip is advice: it sits before the state and is the first part to drop.
  const next = width >= 60 && view.context.next ? paint.fg("accent", view.context.next) : undefined;
  const rights = [
    join([next, state, queued, dim(m.duration), dim(m.session), dim(m.host ? `@${m.host}` : undefined), report]),
    join([next, state, queued, dim(m.duration), report]), join([next, state, queued, report]),
    join([state, queued, dim(m.duration), report]), join([state, queued, report]), join([state, report]),
  ];
  // Drop optional right-hand metadata before repository facts, changed cwd, or errors.
  const protectedLefts = view.repo.error ? lefts.slice(0, 5) : lefts;
  for (const left of protectedLefts) for (const right of rights) {
    const text = justify(left, right, width);
    if (text !== undefined) return text;
  }
  // No form fits whole. Shorten the path first, down to `pwd /h`. Try the full hint, then the cue, with the changed cwd.
  // If neither fits, drop the cwd and retry both in the same order. Then drop the Git summary, then the rest of the path.
  // From 40 columns up, keep the agent state, at least `git ✗` for a Git alert and at least `report` for a hint.
  const repoError = view.repo.error;
  const error = repoError ? paintAlert(paint, repoError, aged) : undefined;
  const gitShort = repoError ? paintAlert(paint, repoError, aged, repoError.compact) : undefined;
  const cue = hint ? paint.fg("warning", REPORT_CUE) : undefined;
  const cwd = dim(view.repo.cwd);
  const forms: [string, string | undefined][] = [
    [join([state, report]), join([cwd, error])], [join([state, cue]), join([cwd, error])],
    [join([state, report]), error], [join([state, cue]), error], [join([state, cue]), gitShort],
  ];
  const tailWidth = (tail?: string) => tail ? visibleWidth(tail) + 3 : 0;
  // The path keeps at least `pwd /h` while a form of the list fits; else the last form stays and the path gives way.
  const [right, tail] = forms.find(([right, tail]) => visibleWidth(right) + 2 + tailWidth(tail) + PATH_MIN <= width) ?? forms.at(-1)!;
  const path = fit(lefts.at(-1)!, Math.max(0, width - visibleWidth(right) - 2 - tailWidth(tail)));
  return justify(join([path, tail]), right, width) ?? fit(join([path, tail]), width);
}
/** The short cue of the report hint on a narrow directory row. `/ops-footer` with no argument shows the same report. */
const REPORT_CUE = "report";
/** The fewest cells of the path on a narrow directory row before the hint and the Git summary shorten. */
const PATH_MIN = "pwd /h".length;
/** Repository candidates keep the opening directory ahead of optional Git facts. */
function repoCandidates(view: View, paint: Paint, aged: Aged): string[] {
  const r = view.repo;
  const sep = paint.fg("dim", " · ");
  const join = (parts: readonly (string | undefined)[]) => joinParts(parts, sep);
  // The directory name leads in bold text weight; branch, worktree count, and path recede so the name reads at a glance.
  const name = r.name ? paint.bold(paint.fg("text", r.name)) : undefined;
  const base = name ? joinParts([name, r.branch ? paint.fg("dim", r.branch) : undefined], " ") : undefined;
  const branch = r.branch ? paint.fg("dim", r.branch) : undefined;
  const facts = r.facts.length ? paint.fg("accent", r.facts.join(" · ")) : undefined;
  const compact = r.compactFacts.length ? paint.fg("accent", r.compactFacts.join(" · ")) : undefined;
  const trees = r.worktrees ? paint.fg("dim", r.worktrees) : undefined;
  const path = r.pwd.replace(/^pwd /, "");
  const pwd = paint.fg("dim", "pwd ") + (name ? paint.fg("dim", path) : paint.bold(paint.fg("text", path)));
  const cwd = r.cwd ? paint.fg("dim", r.cwd) : undefined;
  const error = r.error ? paintAlert(paint, r.error, aged) : undefined;
  return [join([base, facts, trees, pwd, cwd, error]), join([base, compact, pwd, cwd, error]),
    join([base, pwd, cwd, error]), join([branch, pwd, cwd, error]), join([pwd, cwd, error]), join([pwd, cwd]), pwd];
}
/** Model identity replaces the lower-left directory. Usage and costs stay on the right. */
export function modelUsageRow(view: View, width: number, paint: Paint): string {
  const m = view.model;
  const level = m.thinking ? thinkingLevel(paint, m.thinking) : undefined;
  const identity = (provider: boolean, thinking: boolean) => joinParts([
    (provider ? paint.fg("muted", `${m.provider}/`) : "") + paint.fg("text", m.model), thinking ? level : undefined,
  ], paint.fg("dim", " · "));
  const lefts = [identity(width >= 80, true), identity(false, true), identity(false, false)];
  const usage = m.tokens ? paint.fg("muted", m.tokens) : "";
  for (const left of lefts) {
    if (width >= 120) {
      const text = justify(left, usage, width);
      if (text !== undefined) return text;
    }
    if (visibleWidth(left) <= width) return left;
  }
  return fit(lefts.at(-1)!, width);
}
/**
 * Pair the memory stack with quota rows. On narrow terminals keep separate rows, not overlapping columns.
 * Beside the stack, the quota rows wrap in the space that the shortest form of each memory row leaves. When that takes
 * as many rows as the quota rows and the memory rows one below the other, the memory rows give way and go below the quota rows.
 * When the paired rows show fewer alerts or no `+N` where the rows at full width show them, `apart` holds the rows one below
 * the other; the row budget takes them when they cost no account, no memory row and no services alert.
 */
function quotaMemoryRows(view: View, width: number, paint: Paint, aged: Aged, now: number, stack: boolean): { rows: QuotaRow[]; apart?: QuotaRow[] } {
  const quotas = view.quota ? quotaRows(view.quota, width, paint, aged, now, stack) : [];
  const memory = view.memory.map(g => ({ group: g, candidates: [g.text, g.compact, g.minimal]
    .map(text => hyperlink(paint, g.url, g.alert ? paintAlert(paint, g, aged, text) : paint.fg("muted", text))) }));
  if (!memory.length) return { rows: quotas };
  const apart = [...quotas, ...memory.map(m => ({ text: justify("", pick(m.candidates, width) ?? fit(m.candidates[2], width), width)!, alert: m.group.alert, memory: true }))];
  if (width >= 100) {
    // Reserve the minimum width of the memory row beside each quota row first; try richer forms in the remaining space.
    const leftWidth = (row: number) => row < memory.length ? width - visibleWidth(memory[row].candidates[2]) - 2 : width;
    const roomy = memory.every((_, row) => leftWidth(row) >= 25);
    const lefts = view.quota && roomy ? quotaRows(view.quota, leftWidth, paint, aged, now, stack) : [];
    const shown = (rows: QuotaRow[]) => rows.flatMap(row => row.accounts ?? []).join("\n");
    if (!quotas.length || (shown(lefts) === shown(quotas) && Math.max(lefts.length, memory.length) < quotas.length + memory.length)) {
      const paired = Array.from({ length: Math.max(lefts.length, memory.length) }, (_, i) => {
        const left = lefts[i], right = memory[i];
        if (!right) return left;
        const text = right.candidates.map(candidate => justify(left?.text ?? "", candidate, width)).find(s => s !== undefined);
        return text === undefined ? undefined : { ...left, text, alert: Boolean(left?.alert || right.group.alert), memory: true };
      });
      if (paired.every(row => row !== undefined)) {
        // Decide by what the quota forms show, not by the row text: the alert keys and the `+N` count.
        const alerts = (rows: QuotaRow[]) => new Set(rows.flatMap(row => row.alerts ?? []));
        const beside = alerts(lefts), more = (rows: QuotaRow[]) => rows.some(row => row.more);
        const hides = [...alerts(quotas)].some(key => !beside.has(key)) || (more(quotas) && !more(lefts));
        return hides ? { rows: paired as QuotaRow[], apart } : { rows: paired as QuotaRow[] };
      }
    }
  }
  return { rows: apart };
}
/** Rows above the editor (location, bar) and rows below it (model, quotas, memory, services). */
export interface Sections { above: string[]; below: string[] }
/** The location, bar and model rows always stay. The other rows share what is left of `maximumRows`. */
const FIXED_ROWS = 3;
interface Budget { kept: QuotaRow[]; hint: boolean; dropped: string[] }
/**
 * Fit the optional rows into the row budget. Alert rows keep priority, then memory rows, then quiet rows in display order.
 * A family row counts as one row; a family row that wraps counts as one row for each line.
 * When quota rows do not fit, accounts drop until the rows of the others fit: `no login` accounts first, then the last
 * accounts in identity order; accounts with an alert drop last. The Codex account that carries `route ✗` has an alert.
 * Quiet accounts also drop before a memory row or a services alert drops. The accounts that stay keep identity order.
 * The last quota row that stays shows `+N` for the N dropped accounts. When no row shows `+N` (no quota row is left, or the
 * last account has its narrow form), the report hint shows.
 * A kept account whose form hides one of its alerts, and a route error that no kept row shows, also give the report hint.
 * A quota row pairs with a memory row at the cost of an alert only when the rows one below the other do not fit.
 * `dropped` holds the labels of the dropped accounts for the report.
 * The Claude stack stays only when its rows fit whole: every account, the most memory rows and the services alert that the slots allow.
 * Else the Claude accounts share one row again and the rules above apply to that row, so the stack never drops an account, a memory row or an alert.
 * A whole stack that hides an alert window or the route error gives way to the shared Claude row when that row fits whole too
 * and shows an alert that the stack hides.
 */
function budgetRows(view: View, settings: Settings, width: number, paint: Paint, aged: Aged, now: number, stack = true): Budget {
  const slots = Math.max(0, settings.maximumRows - FIXED_ROWS);
  const services = servicesRow(view, width, paint, aged, false);
  const rank = (current: View, quotas: QuotaRow[]) => {
    const optional: QuotaRow[] = [...quotas, ...(services ? [services] : [])];
    // Keep alerts first, then the memory stack, then quiet quota and service rows.
    const ranked = optional.map((row, i) => ({ row, i })).sort((a, b) => Number(b.row.alert) - Number(a.row.alert) || Number(Boolean(b.row.memory)) - Number(Boolean(a.row.memory)) || a.i - b.i);
    const keep = new Set(ranked.slice(0, slots).map(r => r.i));
    const hint = optional.some((row, i) => !keep.has(i) && (row.alert || row.memory || (current.memory.length > 0 && i < quotas.length)));
    const complete = optional.every((row, i) => !row.accounts || keep.has(i));
    const kept = optional.filter((_, i) => keep.has(i));
    // What the rows show besides the accounts, in the order of priority: the services alert, then the memory rows.
    const score = [Number(Boolean(services?.alert && kept.includes(services))), kept.filter(row => row.memory).length];
    return { optional, hint, complete, kept, score };
  };
  const compare = (a: number[], b: number[]) => a[0] - b[0] || a[1] - b[1];
  const select = (current: View, stacked = stack) => {
    const { rows, apart } = quotaMemoryRows(current, width, paint, aged, now, stacked);
    const paired = rank(current, rows);
    if (!apart) return paired;
    // The memory rows pair only when that hides no alert, or when the rows one below the other would cost an account,
    // a memory row or the services alert. Then the report hint tells of the hidden alert.
    const separate = rank(current, apart);
    return separate.complete && compare(separate.score, paired.score) >= 0 ? separate : paired;
  };
  type Selection = ReturnType<typeof select>;
  // The best score that the slots allow: a kept memory row takes a slot, alone or beside a quota row.
  const alertSlot = Number(Boolean(services?.alert) && slots > 0);
  const most = [alertSlot, Math.min(view.memory.length, slots - alertSlot)];
  const whole = (s: Selection) => s.complete && compare(s.score, most) === 0;
  const first = select(view);
  // What the kept rows leave out with no sign of their own: an alert of a shown account that its form hides, or the route error,
  // which shows only on a Codex account. The report hint tells of both.
  const routeKey = view.quota?.route?.alert?.key;
  const unseen = (kept: QuotaRow[]) => kept.some(row => row.hidden?.length) || (routeKey !== undefined && !kept.some(row => row.alerts?.includes(routeKey)));
  if (view.quota && whole(first) && unseen(first.kept) && stack && stacks(view.quota)) {
    // The whole stack hides an alert. The shared Claude row takes its place when it fits whole too (no account, memory row
    // or services alert lost) and shows an alert that the stack hides.
    const shown = (s: Selection) => new Set(s.kept.flatMap(row => row.alerts ?? []));
    const shared = select(view, false), stacked = shown(first);
    if (whole(shared) && [...shown(shared)].some(key => !stacked.has(key))) return { kept: shared.kept, hint: shared.hint || unseen(shared.kept), dropped: [] };
  }
  if (!view.quota || whole(first)) return { kept: first.kept, hint: first.hint || unseen(first.kept), dropped: [] };
  // The stack does not fit whole: the Claude accounts share one row, and the accounts drop from those rows, never for the stack.
  if (stack && stacks(view.quota)) return budgetRows(view, settings, width, paint, aged, now, false);
  const quota = view.quota;
  const shown = quota.accounts.filter(a => first.optional.some(row => row.accounts?.includes(a.label)));
  const placed = placedAccounts(quota), home = placed[routeHome(quota, placed)]?.label;
  const alert = (label: string) => quota.alerts.some(a => a.key.startsWith(`quota:${label}:`)) || (label === home && quota.route?.alert !== undefined);
  // The order in which accounts stay: alerts, then accounts with a login, then `no login`; identity order inside each group.
  const order = shown.map((a, i) => ({ a, i })).sort((x, y) => Number(alert(y.a.label)) - Number(alert(x.a.label))
    || Number(x.a.login === false) - Number(y.a.login === false) || x.i - y.i).map(x => x.a.label);
  const alerts = order.filter(alert).length;
  // Try fewer accounts. Among the sets whose accounts all show, keep the one that shows the most alerts and memory rows,
  // then the most accounts. Accounts with an alert drop only when no set that holds all of them shows all its accounts.
  let best: (Selection & { dropped: string[] }) | undefined = first.complete ? { ...first, dropped: [] } : undefined;
  for (let room = order.length - 1; room >= 0 && !(best && (room < alerts || whole(best))); room--) {
    const stay = new Set(order.slice(0, room));
    const dropped = shown.map(a => a.label).filter(label => !stay.has(label));
    const next = select({ ...view, quota: { ...quota, accounts: quota.accounts.filter(a => stay.has(a.label)), more: dropped.length } });
    if (next.complete && (!best || compare(next.score, best.score) > 0)) best = { ...next, dropped };
  }
  // With no account left every set is complete, so the loop always finds one.
  const chosen = best!;
  // A dropped account always shows: `+N` on the last quota row, else the report hint. The narrow and the compact form of
  // an account have no `+N`, so the form of the kept quota rows decides.
  const counted = chosen.dropped.length === 0 || chosen.kept.some(row => row.more);
  return { kept: chosen.kept, hint: first.hint || chosen.hint || !counted || unseen(chosen.kept), dropped: chosen.dropped };
}
/** Labels of the quota accounts that the row budget drops at this width. The report uses this. */
export function droppedQuotaAccounts(data: DashboardSnapshot, context: ContextService, settings: Settings, width: number, now = Date.now()): string[] {
  let ctx: ContextState;
  try { ctx = context.state(); } catch { ctx = unknownContext; }
  width = Number.isFinite(width) ? Math.max(0, Math.floor(width)) : 0;
  return width >= 40 ? budgetRows(buildView(data, ctx, settings, now), settings, width, plainPaint, never, now).dropped : [];
}
/**
 * Compose the footer rows. Pure: the same inputs give the same rows. `aged` reports which alert keys have decayed.
 * The row texts do not depend on `stacked`; only the order and the section do.
 * Not stacked (v3): location and bar above the editor; model, quotas, memory, services below it.
 * Stacked (v4): all rows below the editor: model, location, bar, quotas, memory, services.
 * `maximumRows` counts both parts; quota rows keep priority over services. `minimumRows` pads below the editor.
 * Below 80 columns the narrow rules apply with the model row kept to 40 columns; below 40 the bar and one compact row; below 20 the bar only.
 */
function compose(stacked: boolean, data: DashboardSnapshot, context: ContextService, settings: Settings, width: number, paint: Paint, now: number, aged: Aged): Sections {
  width = Number.isFinite(width) ? Math.max(0, Math.floor(width)) : 0;
  if (width === 0) return { above: [], below: [] };
  let ctx: ContextState, failed = false;
  try { ctx = context.state(); } catch { ctx = unknownContext; failed = true; }
  const view = buildView(data, ctx, settings, now);
  const bar = contextRow(ctx, view, width, paint, failed);
  const above: string[] = [], below: string[] = [];
  // The rows that v3 puts above the editor follow the first row below it in v4.
  const top = stacked ? below : above;
  if (width >= 40) {
    const { kept, hint } = budgetRows(view, settings, width, paint, aged, now);
    below.push(modelUsageRow(view, width, paint));
    top.push(locationRow(view, width, paint, aged, hint), bar);
    below.push(...kept.map(row => row.text));
  } else if (width >= 20) { below.push(compactRow(view, width, paint, aged)); top.push(bar); }
  else top.push(bar);
  const fitRows = (rows: string[]) => rows.map(line => fit(line, width));
  const lines = fitRows(below.slice(0, Math.max(0, settings.maximumRows - above.length)));
  while (above.length + lines.length < settings.minimumRows) lines.push("");
  return { above: fitRows(above), below: lines };
}
/** The v3 footer. Above the editor: location and agent state, bar. Below it: model and costs, quotas, memory, services. */
export function dashboardSections(data: DashboardSnapshot, context: ContextService, settings: Settings, width: number, paint: Paint = plainPaint, now = Date.now(), aged: Aged = never): Sections {
  return compose(false, data, context, settings, width, paint, now, aged);
}
/** The v4 footer. No row above the editor. Below it: model and costs, location and agent state, bar, quotas, memory, services. */
export const stackedSections: SectionLayout = (data, context, settings, width, paint = plainPaint, now = Date.now(), aged = never) =>
  compose(true, data, context, settings, width, paint, now, aged);
/** The v3 rows as one list in display order: the rows above the editor, then the rows below it. */
export function dashboardRows(data: DashboardSnapshot, context: ContextService, settings: Settings, width: number, paint: Paint = plainPaint, now = Date.now(), aged: Aged = never): string[] {
  const { above, below } = dashboardSections(data, context, settings, width, paint, now, aged);
  return [...above, ...below];
}
function marker(s: StatusSnapshot, now: number): string {
  const age = freshness(s, now);
  return s.state === "error" ? "ERR" : s.state === "warning" ? "WARN" : age === "stale" ? "STALE" : s.state === "unknown" ? "n/a" : "ok";
}
function serviceText(s: IntegrationSnapshot, now: number): string {
  const status = marker(s, now);
  if (s.source === "work") {
    const values = [status === "ok" ? "" : status,
      s.working === undefined ? "" : `working:${s.working}`, s.blocked === undefined ? "" : `blocked:${s.blocked}`,
      s.done === undefined ? "" : `done:${s.done}`, s.prompts === undefined ? "" : `prompts:${s.prompts}`,
      s.background === undefined ? "" : `background:${s.background}`, s.dirty === undefined ? "" : `dirty:${s.dirty}`,
      s.review ? "REVIEW" : "", s.deploy ? "DEPLOY" : ""];
    return `QUEUE ${values.filter(Boolean).join(" ")}`;
  }
  if (s.source === "MCP") return `MCP ${status} ${s.active ?? "?"}/${s.configured ?? "?"} failed:${s.failed ?? "?"}${s.failedNames?.length ? ` (${s.failedNames.join(",")})` : ""}`;
  return `${s.source} ${status}${s.index ? ` index:${s.index}` : ""}`;
}
/** Every value the footer hides stays here: tokens, cache, cost, host, session, paths, worktrees, all windows with absolute resets, counts, routing, freshness. */
/** The report line for a missing `Antigravity` row. It holds the reason only, never text of the `agy` payload. */
function antigravityAbsentLine(absent: DashboardSnapshot["antigravityAbsent"], timeZone?: string): string {
  // An edition of the kit without agy has no Antigravity row, so the report gives no reason for it.
  if (!absent || !hasHarness("agy")) return "";
  const reason = absent.reason === "no-agy" ? "agy is not on the PATH"
    : absent.reason === "no-sign-in" ? `no agy sign-in file; on a computer that keeps the sign-in in a keyring, set antigravityUsage to "on"`
    : absent.reason === "back-off" ? `agy asked for a sign-in or did not answer in time; no run until ${new Date(absent.until).toISOString()} (local ${formatLocalTime(absent.until, timeZone)})`
    : absent.reason === "api-key" ? "agy has an API-key sign-in, which has no account quota"
    : `antigravityUsage is "off"`;
  return `ANTIGRAVITY not shown: ${reason}`;
}
/** The report line for a missing `OpenRouter` row. It holds the reason only, never the key or text of the payload. */
function openrouterAbsentLine(absent: DashboardSnapshot["openrouterAbsent"]): string {
  if (!absent) return "";
  const reason = absent.reason === "no-key" ? "no key in OPENROUTER_API_KEY or the openrouter provider of Pi"
    : absent.reason === "no-limit" ? "the key has no budget limit; set a limit on the key at OpenRouter for a row"
    : absent.reason === "zero-limit" ? "the budget limit of the key is $0, so it has nothing to meter"
    : absent.reason === "rejected" ? "the key endpoint refused the key"
    : `openrouterUsage is "off"`;
  return `OPENROUTER not shown: ${reason}`;
}
/** `timeZone`: the setting of the same name; every local time of the report uses it. */
export function detailedReport(data: DashboardSnapshot, context: ContextService, now = Date.now(), rows?: { settings: Settings; width: number }, timeZone = rows?.settings.timeZone): string {
  const dropped = rows ? droppedQuotaAccounts(data, context, rows.settings, rows.width, now) : [];
  const s = data.session;
  let contextReport: string;
  try { contextReport = context.report().split("\n").map(safeText).join("\n"); }
  catch { contextReport = "CTX report unavailable"; }
  const freshnessLine = (name: string, snapshot: StatusSnapshot) => `${name}: ${marker(snapshot, now)}; checked:${snapshot.checkedAt || "never"}; lifetime:${snapshot.staleAfter}ms; ${snapshot.summary}`;
  const limits = data.limits, google = currentGoogle(data.google, now);
  const iso = (epoch: number) => new Date(epoch).toISOString();
  // Every configured Codex account gets a period line. The date is cached evidence: the line never names it a billing or renewal date.
  const periodLine = (a: NonNullable<typeof limits>["accounts"][number]) => {
    const p = a.login === false ? undefined : a.period;
    const source = a.login === false ? "none (no login)" : p ? `${p.source}; collected:${p.collectedAt !== undefined ? iso(p.collectedAt) : "unknown"}` : "not supported for this login";
    if (p?.endsAt === undefined) return `${a.label} period end: unavailable; source:${source}; billing date not verified`;
    const state = periodState(p.endsAt, p.providerCheckedAt, now);
    const checked = p.providerCheckedAt !== undefined ? `${iso(p.providerCheckedAt)} (${formatRelative(now - p.providerCheckedAt)} ago)` : "age unknown";
    return `${a.label} period end: ${iso(p.endsAt)} (local ${formatLocalTime(p.endsAt, timeZone)}); state:${state}${state === "past" ? " (not an upcoming charge)" : ""}; provider checked:${checked}; source:${source}; billing date not verified`;
  };
  const windows = (a: { windows: NonNullable<typeof limits>["accounts"][number]["windows"] }) => a.windows.map(w => w.unavailable ? `${w.name} n/a` : `${w.name} ${w.amount ?? `${Math.round(w.percent ?? 0)}%`}${w.resetsAt ? ` resets ${new Date(w.resetsAt).toISOString()} (${formatWhen(w.resetsAt, timeZone)}, in ${formatRelative(w.resetsAt - now)})` : ""}`).join("; ");
  return [
    `MODEL ${s.state} ${s.provider}/${s.model} think:${s.thinking}`,
    `Session:${s.session}; host:${s.hostname}; remote:${s.remote ? "yes" : "no"}; duration:${Math.max(0, Math.floor((now - s.startedAt) / 1000))}s`,
    `Started in:${s.startedIn}`,
    `Cwd:${s.cwd}`,
    `Input:${s.input}; output:${s.output}; cache-read:${s.cacheRead}; cache-write:${s.cacheWrite}; reported cost:$${s.cost.toFixed(6)}`,
    `TOOLS active:${s.tools}; published extension statuses:${data.extensionStatuses}; prompts:${s.pending ? "pending (count unavailable)" : "none"}`,
    data.languageStatus ?? "",
    data.conflict ? "Warning: Powerline may also own the footer. Disable one footer extension." : "Footer ownership: ops-footer when enabled; Pi default when disabled.",
    freshnessLine("REPO", data.git),
    data.git.repo ? `Repository:${data.git.repo}; branch:${data.git.branch}; staged:${data.git.staged}; unstaged:${data.git.unstaged}; untracked:${data.git.untracked}; ahead:${data.git.ahead ?? "n/a"}; behind:${data.git.behind ?? "n/a"}; worktrees:${data.git.worktrees}; current:${data.git.worktree}` : "",
    limits ? [freshnessLine("LIMITS", limits), `route:${limits.route.selected ?? "n/a"} (${limits.route.state})`,
      ...limits.accounts.map(a => a.login === false ? `${a.label}: no login` : `${a.label}: ${a.state}; ${windows(a) || "no windows"}${a.plan ? `; plan:${a.plan}` : ""}${a.expired ? "; login expired" : ""}`),
      "Period end: the saved subscription active-until time of the account login. It is cached evidence, not a verified billing, renewal or payment date. Provider checked is the age of the evidence; collected is only the local read. Stale: the provider check is over 24 hours old or its time is unknown.",
      ...limits.accounts.map(periodLine)].join("\n") : "LIMITS unavailable",
    data.anthropic ? [freshnessLine("ANTHROPIC", data.anthropic), `source:${data.anthropic.source ?? "n/a"}; plan:${data.anthropic.plan ?? "n/a"}`,
      ...data.anthropic.accounts.map(a => `${a.label}: ${a.state}; ${windows(a) || "no windows"}${a.expired ? "; login expired" : ""}`)].join("\n") : "ANTHROPIC not detected (see /anthropic-usage)",
    data.copilot ? [freshnessLine("COPILOT", data.copilot), `source:${data.copilot.source ?? "n/a"}; plan:${data.copilot.plan ?? "n/a"}`,
      ...data.copilot.accounts.map(a => `${a.label}: ${a.state}; ${a.windows.map(w => w.unavailable ? `${w.name} n/a` : `${w.name} ${Math.round(w.percent ?? 0)}%${w.entitlement !== undefined && w.remaining !== undefined ? ` (${Math.round(w.entitlement - w.remaining)}/${Math.round(w.entitlement)} used)` : ""}${w.resetsAt ? ` resets ${new Date(w.resetsAt).toISOString()} (in ${formatRelative(w.resetsAt - now)})` : ""}`).join("; ") || "no windows"}`)].join("\n") : "COPILOT not detected (see /copilot-usage)",
    google ? [freshnessLine("GOOGLE", google), ...google.accounts.map(a => `${a.label}: ${a.state === "unknown" ? "unknown" : windows(a)}`)].join("\n") : "GOOGLE not detected",
    data.antigravity ? [freshnessLine("ANTIGRAVITY", data.antigravity), ...data.antigravity.accounts.map(a => `${a.label}: ${a.state}; ${windows(a) || "no windows"}`),
      ...data.antigravity.other.map(g => `Antigravity group ${safeText(g.name)}: ${windows(g) || "no windows"}`)].join("\n") : antigravityAbsentLine(data.antigravityAbsent, timeZone),
    data.openrouter ? [freshnessLine("OPENROUTER", data.openrouter), ...data.openrouter.accounts.map(a => `${a.label}: ${a.state}; ${windows(a) || "no windows"}${a.note ? `; ${a.note.full}` : ""}`)].join("\n")
      : openrouterAbsentLine(data.openrouterAbsent),
    dropped.length ? `Quota rows not shown: ${dropped.join(", ")}. The row budget is maximumRows:${rows!.settings.maximumRows} in the ops-footer settings; a larger value shows them.` : "",
    ...data.integrations.map(i => freshnessLine(i.source, i) + "; " + serviceText(i, now)),
    ...memoryGroups(data, now).map(g => g.text),
    data.memory?.wiki ? "Wiki suggestions are manual advice after edits or capture reminders; no task runs automatically. Tool activity excludes unreported background work." : "",
    "Retry backoff has no public extension event. The state stays working until agent_settled.",
    "The footer hides healthy, zero-value, and implementation facts. This report retains them.",
    contextReport,
  ].filter(Boolean).join("\n");
}
export type SectionLayout = typeof dashboardSections;
/** Width and version cache plus alert decay. The decay map is the only state; row composition stays pure. `layout` selects the row composer; the runtime passes the session layout. */
export class FooterRenderer {
  private cache?: { width: number; version: number; sections: Sections };
  private firstSeen = new Map<string, number>();
  private snapshot: () => DashboardSnapshot;
  private context: ContextService;
  private settings: () => Settings;
  private paint: Paint;
  private clock: () => number;
  private layout: () => SectionLayout;
  constructor(snapshot: () => DashboardSnapshot, context: ContextService, settings: () => Settings, paint: Paint, clock = Date.now, layout: () => SectionLayout = () => dashboardSections) {
    this.snapshot = snapshot; this.context = context; this.settings = settings; this.paint = paint; this.clock = clock; this.layout = layout;
  }
  sections(width: number, version: number): Sections {
    if (this.cache?.width === width && this.cache.version === version) return this.cache.sections;
    const now = this.clock(), data = this.snapshot(), settings = this.settings();
    const keys = new Set(alertKeys(data, this.context, settings, now));
    for (const key of [...this.firstSeen.keys()]) if (!keys.has(key)) this.firstSeen.delete(key);
    for (const key of keys) if (!this.firstSeen.has(key)) this.firstSeen.set(key, now);
    const aged: Aged = key => this.firstSeen.has(key) && now - this.firstSeen.get(key)! >= ALERT_DECAY_MS;
    const sections = this.layout()(data, this.context, settings, width, this.paint, now, aged);
    this.cache = { width, version, sections };
    return sections;
  }
  /** Rows below the editor (the Pi footer). */
  render(width: number, version: number): string[] { return this.sections(width, version).below; }
  /** Rows above the editor (a Pi widget). */
  renderAbove(width: number, version: number): string[] { return this.sections(width, version).above; }
  invalidate(): void { this.cache = undefined; }
}
