import { createHash } from "node:crypto";
import { A2UI_BASIC_CATALOG, A2UI_DRAFT_KEY, A2UI_LIMITS, A2UI_MAX_LENGTH, A2UI_VERSION } from "../../walkr/src/a2ui.js";
import { shortSubject, truncateTask, type OwnerRow, type RowOption } from "./rows.ts";

/**
 * Pure A2UI v1.0 surface builder for the two-column owner-task rail (the layout contract with the owner-rail mod of the Herdr app; see `docs/owner-popup.md`).
 * Builds one independent surface per coordinator terminal (`owner-tasks:<address>`).
 * The `root` Column carries `owner_rail_layout: "two-column"`; its children are `header`, optional lines, and `body`
 * (a Row of `left`, open rows stacked with their answers, and `right`, one Row with a check box for each answered row).
 * Uses only standard components (`Text`, `Row`, `Column`, `Button`, `TextField`), so a mod that does not know the
 * contract draws the surface stacked. Binds `/rows/<label>/other` (always `""` in the model) only on each open row's
 * `other_<label>` TextField and its own `use_text_<label>` Button; renderers retain unsent typed text by `walkr_draftKey`.
 */

export const SURFACE_ID_PREFIX = "owner-tasks:";
export const CHIP_CHARS = 60;
/** The most characters of a name or a space name of a coordinator group (text of another process) on the surface. */
export const HEADING_CHARS = 60;
/** The title of a surface whose group has no space name. */
export const DEFAULT_TITLE = "Owner tasks";
/** The most characters of one "Other answer" custom text that the producer accepts (`walkr_maxLength`). */
export const CUSTOM_TEXT_MAX = 1000;

export type DeciderStatusWord = "decider ..." | "decider" | "no decider";

export interface RowViewState {
	row: OwnerRow;
	selectedOptionId: string | null;
	/** The text that is the answer of the row (from "Use text"); a non-empty text wins over `selectedOptionId`. */
	customText: string;
	confirmed: boolean;
	/** The check box of the row: only a checked row with a valid answer goes into the send line. */
	checked: boolean;
	/**
	 * The version of the answer of the row. It changes when the answer is set, replaced or cleared. The Confirm Button
	 * carries it as the literal `answerVersion`, so a Confirm approves only the answer that its surface showed.
	 */
	answerVersion?: number;
	/**
	 * The row took over an answer from a row that was risky in the old report (by words or by the decider). It needs a
	 * Confirm as a risky row does, until its Confirm or until the risk result of the new report.
	 */
	riskHold?: boolean;
	/**
	 * Producer-assigned question identity carried as `walkr_draftKey` on `other_<label>`: stays equal across redraws,
	 * replacements, and report revisions where the producer carries the row's identity; changes whenever it does not.
	 */
	draftKey?: string;
}

export interface CoordinatorGroup {
	address: string;
	revision: string;
	reportDigest?: string;
	/** The terminal at the report (`TerminalRecord.instance`): a send goes only to this one. */
	instance?: string;
	name?: string;
	/** The space of the coordinator terminal (the label `where` before its last " / "): the title of the surface. */
	space?: string;
	excerpt: string;
	rows: RowViewState[];
	deciderStatus: DeciderStatusWord;
	statusMessage: string;
	/** A press of Send was accepted and its send runs: the surface shows only the small pending form, with no button. */
	receiptPending?: boolean;
	/** `hc send` runs now: only then does the pending form show the line about unsent text. */
	sendRunning?: boolean;
	/**
	 * The coordinator works (a delivered send or a turn-start): the surface has no Send button and refuses `send`
	 * until the next report; the other actions still work.
	 */
	locked?: boolean;
	/** After a delivered send with rows left: the labels of the sent rows, shown as "Receipt pending" until the turn-start. */
	sentPending?: string[];
}

export type ButtonActionName = "choose" | "other" | "toggle" | "confirm" | "send" | "close";
export const BUTTON_ACTIONS: ReadonlySet<string> = new Set<ButtonActionName>(["choose", "other", "toggle", "confirm", "send", "close"]);

/** The context key of a Button that carries the draft of row `<label>`: `other_<label>`, bound to `/rows/<label>/other`. */
export const DRAFT_KEY_PREFIX = "other_";
export const DRAFT_KEY_RE = /^other_[A-Za-z]+$/;

export function draftKey(label: string): string {
	return `${DRAFT_KEY_PREFIX}${label}`;
}

/**
 * The `walkr_draftKey` extension value (1 to 128 visible ASCII chars) for a row's `other_<label>` TextField.
 * Uses the producer-assigned `item.draftKey` when present, else a deterministic fallback hash of the row.
 */
export function rowDraftKey(
	group: Pick<CoordinatorGroup, "address" | "revision">,
	item: Pick<RowViewState, "draftKey" | "row">,
): string {
	if (item.draftKey) return item.draftKey;
	const digest = createHash("sha256")
		.update(`${group.address}\0${group.revision}\0${item.row.label}\0${item.row.text}`)
		.digest("hex")
		.slice(0, 16);
	return `q-${digest}`;
}

export interface RenderedButtonSpec {
	id: string;
	name: ButtonActionName;
	literals: Record<string, string>;
	/** The labels of the rows whose draft this Button context binds (`other_<label>`). */
	drafts: ReadonlySet<string>;
}

export interface SurfaceState {
	coordinators: CoordinatorGroup[];
}

export interface EffectiveAnswer {
	text: string;
	picked: 1 | 2 | 3 | "custom";
}

export interface A2uiComponent {
	id: string;
	component: string;
	weight?: number;
	[key: string]: unknown;
}

export interface SurfaceSpec {
	components: A2uiComponent[];
	dataModel: Record<string, unknown>;
}

export function surfaceIdFor(address: string): string {
	return `${SURFACE_ID_PREFIX}${address}`;
}

/** Extract the coordinator terminal address from a surface ID, or null if not an owner-tasks surface ID. */
export function addressFromSurfaceId(surfaceId: string): string | null {
	if (!surfaceId.startsWith(SURFACE_ID_PREFIX)) return null;
	const address = surfaceId.slice(SURFACE_ID_PREFIX.length);
	return address.length > 0 ? address : null;
}

/** Collapse line breaks and control/format characters so every sent field stays on one line. */
export function singleLineText(text: string): string {
	return text.replace(/[\r\n\t\p{Cc}\p{Cf}\u2028\u2029]+/gu, " ").replace(/\s+/g, " ").trim();
}

/** Clean control/format characters and line breaks, and neutralize row delimiters (`;`, `[`, `]`). */
export function sanitizeSendField(text: string): string {
	return singleLineText(text)
		.replace(/;/g, ",")
		.replace(/\[/g, "(")
		.replace(/\]/g, ")")
		.replace(/\s+/g, " ")
		.trim();
}

export function effectiveAnswer(item: RowViewState): EffectiveAnswer | null {
	const custom = singleLineText(item.customText);
	if (custom.length > 0) {
		return { text: custom, picked: "custom" };
	}
	if (!item.selectedOptionId) return null;
	const optionIndex = item.row.options.findIndex((opt) => opt.id === item.selectedOptionId);
	if (optionIndex >= 0) {
		const rank = (optionIndex + 1) as 1 | 2 | 3;
		const clean = singleLineText(item.row.options[optionIndex].text);
		return clean ? { text: clean, picked: rank } : null;
	}
	const fallback = item.row.candidates.find((opt) => opt.id === item.selectedOptionId);
	if (fallback) {
		const clean = singleLineText(fallback.text);
		return clean ? { text: clean, picked: 1 } : null;
	}
	return null;
}

/** True when the answer of a row needs a Confirm press: the row is risky, or it holds the risk of the old report. */
export function needsConfirm(item: RowViewState): boolean {
	return item.row.risky || Boolean(item.riskHold);
}

/** True only when a row has an answer and, if risky, has been explicitly confirmed. */
export function isRowConfirmed(item: RowViewState): boolean {
	if (!effectiveAnswer(item)) return false;
	return !needsConfirm(item) || item.confirmed;
}

/** True when a risky row has a picked option or typed custom text that still needs `confirm`. */
export function isRowPendingConfirm(item: RowViewState): boolean {
	return needsConfirm(item) && !item.confirmed && effectiveAnswer(item) !== null;
}

/**
 * True when a row is answered: checked, with a valid answer, and confirmed when risky. An answered row is drawn in
 * `right` and goes into the send line; every other row is open and drawn in `left`.
 */
export function isRowAnswered(item: RowViewState): boolean {
	if (!item.checked || !isRowConfirmed(item)) return false;
	const ans = effectiveAnswer(item);
	return Boolean(ans && sanitizeSendField(item.row.label) && sanitizeSendField(ans.text));
}

/** The visible answered rows that go into the send line, in report order: Send carries only answers the owner can see. */
export function sendableRows(group: CoordinatorGroup): RowViewState[] {
	const cardsGroup = group.receiptPending ? { ...group, receiptPending: false } : group;
	return resolveSurfaceLayout(cardsGroup).answeredRows;
}

function answersVersionOf(rows: readonly RowViewState[]): string {
	return rows.map((item) => `${item.row.label}:${item.answerVersion ?? 0}`).join(",");
}

/**
 * Format the single `[Owner popup]` line sent back to one coordinator (without any receipt suffix).
 * Cleans control/format characters and line breaks in every field and replaces `;`, `[`, `]` with `,`, `(`, `)`.
 * Only the rows of `sendableRows` go in: a row needs its check box, and a risky row needs its Confirm press.
 */
export function formatSendLine(group: CoordinatorGroup): string | null {
	const parts: string[] = [];
	for (const item of sendableRows(group)) {
		const ans = effectiveAnswer(item) as EffectiveAnswer;
		const label = sanitizeSendField(item.row.label);
		const subject = sanitizeSendField(shortSubject(item.row.text));
		parts.push(`[${label}] ${subject}: ${sanitizeSendField(ans.text)}`);
	}
	if (parts.length === 0) return null;
	return `[Owner popup] ${parts.join("; ")}`;
}

export function coordinatorHeading(group: Pick<CoordinatorGroup, "address" | "name">): string {
	return group.name ? `${group.name} · ${group.address}` : group.address;
}

/**
 * A name or a space name for a group: one line, at most `HEADING_CHARS` characters, or undefined when no text stays.
 * The text comes from another process (an event file or `hc get`), so it is cleaned before it goes into a component.
 */
export function headingText(text: string | undefined): string | undefined {
	const clean = truncateTask(singleLineText(text ?? ""), HEADING_CHARS);
	return clean.length > 0 ? clean : undefined;
}

/** The coordinator in a sentence: `<space> (<address>)` with a space, else `coordinatorHeading`. */
export function coordinatorInText(group: Pick<CoordinatorGroup, "address" | "name" | "space">): string {
	return group.space ? `${group.space} (${group.address})` : coordinatorHeading(group);
}

/** Format one ChoicePicker option label, adding probability and "recommended" only when allowed. */
export function formatOptionLabel(option: RowOption, row: OwnerRow): string {
	if (row.deciderApplied && option.probability !== undefined) {
		const prob = option.probability.toFixed(2);
		if (option.recommended && !row.risky) {
			return `${option.text} (${prob}, recommended)`;
		}
		return `${option.text} (${prob})`;
	}
	return option.text;
}

export function rowTags(item: RowViewState): string[] {
	if (item.row.writing) return ["writing..."];
	if (needsConfirm(item)) {
		return isRowPendingConfirm(item) ? ["risk", "confirm"] : ["risk"];
	}
	if (item.row.kind === "owner_step") return ["owner step"];
	if (item.row.noClearPick) return ["no clear pick"];
	return [];
}

/** The count of the header and of the Send button: the rows that a press of Send sends now. */
export function sendCount(group: CoordinatorGroup): number {
	return sendableRows(group).length;
}

/**
 * Exact version string of the currently visible checked (sendable) answers of a group, bound into `btn_send` as
 * `answerVersion`: changes whenever a visible checked row is added, removed, re-picked, cleared, or marked risky.
 */
export function checkedAnswersVersion(group: CoordinatorGroup): string {
	return answersVersionOf(sendableRows(group));
}

/** The status line of a locked surface: the coordinator works, so Send waits for its next report. */
export function lockedText(group: Pick<CoordinatorGroup, "address" | "name" | "space">): string {
	return `${coordinatorInText(group)} works now. Send is possible again after its next report; you can prepare answers.`;
}

function ext(extensions: Record<string, unknown>): Record<string, unknown> {
	return { "@metadata": { extensions } };
}

/** The text of the one line of an empty `left`: every row of the surface has an answer. */
/** The label prefix of the chosen option of an open row that waits for Confirm: a plain marker, no check mark. */
export const PENDING_PICK_PREFIX = "Chosen: ";

export function allAnsweredText(group: Pick<CoordinatorGroup, "locked">): string {
	return group.locked ? "All rows have an answer." : "All rows have an answer. Press Send.";
}

function formatHiddenLabels(rows: readonly RowViewState[]): string {
	const labels = rows.map((item) => `[${item.row.label}]`);
	if (labels.length <= 6) return labels.join(", ");
	return `${labels.slice(0, 3).join(", ")} ... ${labels[labels.length - 1]}`;
}

function wrapCreateMessages(surfaceId: string, spec: SurfaceSpec): unknown[] {
	return [
		{
			version: A2UI_VERSION,
			createSurface: {
				surfaceId,
				catalogId: A2UI_BASIC_CATALOG,
				components: spec.components,
				dataModel: spec.dataModel,
			},
		},
	];
}

function wrapReplaceMessages(surfaceId: string, spec: SurfaceSpec): unknown[] {
	return [
		{
			version: A2UI_VERSION,
			deleteSurface: {
				surfaceId,
			},
		},
		{
			version: A2UI_VERSION,
			createSurface: {
				surfaceId,
				catalogId: A2UI_BASIC_CATALOG,
				components: spec.components,
				dataModel: spec.dataModel,
			},
		},
	];
}

function wrapUpdateMessages(surfaceId: string, spec: SurfaceSpec): unknown[] {
	return [
		{
			version: A2UI_VERSION,
			updateComponents: {
				surfaceId,
				components: spec.components,
			},
		},
		{
			version: A2UI_VERSION,
			updateDataModel: {
				surfaceId,
				path: "",
				value: spec.dataModel,
			},
		},
	];
}

function fitsStreamLimits(surfaceId: string, spec: SurfaceSpec): boolean {
	if (spec.components.length > A2UI_LIMITS.components) return false;
	const replaceBytes = Buffer.byteLength(JSON.stringify(wrapReplaceMessages(surfaceId, spec)));
	if (replaceBytes > A2UI_LIMITS.bytes) return false;
	const updateBytes = Buffer.byteLength(JSON.stringify(wrapUpdateMessages(surfaceId, spec)));
	return updateBytes <= A2UI_LIMITS.bytes;
}

interface SurfaceLayout {
	spec: SurfaceSpec;
	openRows: RowViewState[];
	hiddenOpen: RowViewState[];
	answeredRows: RowViewState[];
	hiddenAnswered: RowViewState[];
}

function buildRawSurfaceLayout(
	group: CoordinatorGroup,
	maxOpen: number,
	maxAnswered: number,
	maxTextChars?: number,
): SurfaceLayout {
	const components: A2uiComponent[] = [];
	const pending = Boolean(group.receiptPending);
	const totalAnsweredCount = group.rows.filter(isRowAnswered).length;
	const allOpenRows = pending ? [] : group.rows.filter((item) => !isRowAnswered(item));
	const allAnsweredRows = pending ? [] : group.rows.filter(isRowAnswered);
	const openRows = allOpenRows.slice(0, maxOpen);
	const hiddenOpen = allOpenRows.slice(maxOpen);
	const answeredRows = allAnsweredRows.slice(0, maxAnswered);
	const hiddenAnswered = allAnsweredRows.slice(maxAnswered);
	const fieldRows = openRows.filter((item) => !item.row.writing);

	const clip = (text: string, limit = maxTextChars): string =>
		limit !== undefined && text.length > limit ? truncateTask(text, limit) : text;

	// Bound the plain-text bullets even before the layout search can fold an answered row.
	const bulletLimit = Math.min(400, maxTextChars ?? Infinity);
	const cardText = (prefix: string, row: OwnerRow): string => [
		clip(prefix + row.text),
		...(row.context ?? []).slice(0, 2).map((line) => `    - ${clip(line.replace(/\*\*(.+?)\*\*/g, "$1"), bulletLimit)}`),
	].join("\n");

	const surfaceContext = (extra: Record<string, unknown> = {}): Record<string, unknown> => ({
		targetCoordinator: group.address,
		targetRevision: group.revision,
		...extra,
	});
	const rowContext = (label: string, extra: Record<string, unknown> = {}) => surfaceContext({ targetLabel: label, ...extra });
	const useTextContext = (label: string) =>
		rowContext(label, { [draftKey(label)]: { "@path": `/rows/${label}/other` } });
	const button = (id: string, name: ButtonActionName, label: string, variant: string, context: Record<string, unknown>, more: Record<string, unknown> = {}) => {
		components.push({ id: `${id}_lbl`, component: "Text", text: label });
		components.push({ id, component: "Button", child: `${id}_lbl`, variant, ...more, action: { event: { name, context } } });
	};
	const sharedButton = (id: string, name: ButtonActionName, labelId: string, variant: string, context: Record<string, unknown>, more: Record<string, unknown> = {}) => {
		components.push({ id, component: "Button", child: labelId, variant, ...more, action: { event: { name, context } } });
	};

	// Header: title (the space, else "Owner tasks"), coordinator, decider word, total answered count,
	// Send for the visible answered rows (not while locked or pending), Close (not while pending).
	const visibleCount = answeredRows.length;
	const waitingCount = hiddenAnswered.length;
	const baseSendLabel = visibleCount === 1 ? "Send 1 answer" : `Send ${visibleCount} answers`;
	const sendLabel = waitingCount > 0 ? `${baseSendLabel} (${waitingCount} waiting)` : baseSendLabel;
	const headerChildren = ["hdr_title", "hdr_coord", "hdr_status", "hdr_count"];
	components.push({ id: "hdr_title", component: "Text", text: group.space || DEFAULT_TITLE, variant: "h4" });
	components.push({ id: "hdr_coord", component: "Text", text: coordinatorHeading(group), variant: "caption" });
	components.push({ id: "hdr_status", component: "Text", text: group.deciderStatus, variant: "caption" });
	components.push({ id: "hdr_count", component: "Text", text: `${totalAnsweredCount} of ${group.rows.length} answered`, variant: "caption" });
	if (!pending && !group.locked) {
		headerChildren.push("btn_send");
		button(
			"btn_send",
			"send",
			sendLabel,
			visibleCount > 0 ? "primary" : "default",
			surfaceContext({ answerVersion: answersVersionOf(answeredRows) }),
		);
	}
	if (!pending) {
		headerChildren.push("btn_close");
		button("btn_close", "close", "Close", "default", surfaceContext());
	}
	components.push({ id: "header", component: "Row", justify: "spaceBetween", align: "center", children: headerChildren });

	const rootChildren: string[] = ["header"];
	const status = clip([!pending && group.locked ? lockedText(group) : "", group.statusMessage].filter(Boolean).join(" "));
	if (status) {
		rootChildren.push("status_line");
		components.push({ id: "status_line", component: "Text", text: status, variant: "caption" });
	}

	// Shared constant button labels keep repeated rows compact (11 components per open row, 3 per Confirm, 4 per answered row).
	if (fieldRows.length > 0) {
		components.push({ id: "lbl_use_text", component: "Text", text: "Use text" });
	}

	// Left: the pending line, then each open row flat: text, answers side by side, Confirm row, Other answer + Use text.
	// Row IDs (`open_text_<label>`, `row_<label>`, `other_<label>`, `use_text_<label>`) are reused across `left` and
	// `right`, and option/confirm rows use slot indices (`answers_<n>`, `answer_<n>_<i>`, `confirm_row_<n>`,
	// `confirm_<n>`) so same-revision `updateComponents` frames stay within the 200-component limit while keeping every
	// open row's `other_<label>` editor ID stable.
	const leftChildren: string[] = [];
	if (pending || (group.sentPending && group.sentPending.length > 0)) {
		const sent = pending ? "" : `: ${(group.sentPending ?? []).map((label) => `[${label}]`).join(", ")}`;
		leftChildren.push("pending_text");
		components.push({ id: "pending_text", component: "Text", text: `Receipt pending for ${coordinatorInText(group)}${sent}`, variant: "caption" });
	}
	if (pending && group.sendRunning) {
		leftChildren.push("pending_hint");
		components.push({
			id: "pending_hint",
			component: "Text",
			text: "If this takes more than a few seconds, unsent text in the prompt of this coordinator may be the cause. If you find such text there, send or clear it: text that stays can go out together with the answer.",
			variant: "caption",
		});
	}
	let answerSlot = 0;
	let confirmSlot = 0;
	for (const item of openRows) {
		const label = item.row.label;
		const tags = rowTags(item);
		const head = item.row.writing ? `[${label}] · writing answers ...` : tags.length > 0 ? `[${label}] · ${tags.join(" · ")}` : `[${label}]`;
		const sep = item.row.writing || tags.length > 0 ? " — " : " ";
		leftChildren.push(`open_text_${label}`);
		components.push({ id: `open_text_${label}`, component: "Text", text: cardText(head + sep, item.row), variant: "body" });
		if (item.row.writing) continue;
		const options = item.row.options.slice(0, 3);
		if (options.length > 0) {
			answerSlot += 1;
			const answerIds: string[] = [];
			for (let idx = 0; idx < options.length; idx += 1) {
				const opt = options[idx];
				const id = `answer_${answerSlot}_${idx + 1}`;
				// A row in `left` has no answer that counts yet: a chosen option of a risky row waits for Confirm. It gets
				// the Button variant "primary" and the prefix "Chosen: ", never a check mark.
				const chosen = item.checked && item.selectedOptionId === opt.id && singleLineText(item.customText).length === 0;
				answerIds.push(id);
				button(
					id,
					"choose",
					clip(`${chosen ? PENDING_PICK_PREFIX : ""}${formatOptionLabel(opt, item.row)}`),
					chosen ? "primary" : "default",
					rowContext(label, { optionId: opt.id }),
				);
			}
			leftChildren.push(`answers_${answerSlot}`);
			components.push({ id: `answers_${answerSlot}`, component: "Row", align: "center", children: answerIds });
		}
		if (item.checked && isRowPendingConfirm(item)) {
			confirmSlot += 1;
			if (confirmSlot === 1) {
				components.push({ id: "lbl_confirm", component: "Text", text: "Confirm" });
			}
			const ans = effectiveAnswer(item) as EffectiveAnswer;
			leftChildren.push(`confirm_row_${confirmSlot}`);
			// The whole stored answer, not a prefix: the owner confirms the text that they can read. The Text wraps.
			components.push({ id: `confirm_msg_${confirmSlot}`, component: "Text", text: `risk: confirm the answer "${ans.text}"`, variant: "caption", weight: 1 });
			sharedButton(`confirm_${confirmSlot}`, "confirm", "lbl_confirm", "primary", rowContext(label, { answerVersion: String(item.answerVersion ?? 0) }));
			components.push({ id: `confirm_row_${confirmSlot}`, component: "Row", justify: "spaceBetween", align: "center", children: [`confirm_msg_${confirmSlot}`, `confirm_${confirmSlot}`] });
		}
		leftChildren.push(`row_${label}`);
		components.push({
			id: `other_${label}`,
			component: "TextField",
			label: "Other answer",
			placeholder: "Other answer",
			variant: "shortText",
			value: { "@path": `/rows/${label}/other` },
			weight: 1,
			...ext({ [A2UI_MAX_LENGTH]: CUSTOM_TEXT_MAX, [A2UI_DRAFT_KEY]: rowDraftKey(group, item) }),
		});
		sharedButton(`use_text_${label}`, "other", "lbl_use_text", "default", useTextContext(label));
		components.push({ id: `row_${label}`, component: "Row", align: "center", children: [`other_${label}`, `use_text_${label}`] });
	}
	if (hiddenOpen.length > 0) {
		const labels = formatHiddenLabels(hiddenOpen);
		const openPrefix =
			hiddenOpen.length === 1
				? `1 more open row (${labels}) hidden to stay within the display limit.`
				: `${hiddenOpen.length} more open rows (${labels}) hidden to stay within the display limit.`;
		const openNext =
			fieldRows.length > 0
				? hiddenOpen.length === 1
					? "Answer a row above to show it."
					: "Answer a row above to show more."
				: openRows.length > 0
					? "Wait for the writing row above to finish, then answer it to show more."
					: answeredRows.length > 0 && !group.locked
						? "Send visible answers to make room."
						: "Close this view or wait for the next report.";
		leftChildren.push("more_rows_note");
		components.push({
			id: "more_rows_note",
			component: "Text",
			text: `${openPrefix} ${openNext}`,
			variant: "caption",
		});
	}
	if (!pending && allOpenRows.length === 0) {
		leftChildren.push("all_answered_text");
		components.push({ id: "all_answered_text", component: "Text", text: allAnsweredText(group), variant: "caption" });
	}
	components.push({ id: "left", component: "Column", children: leftChildren });

	// Right: one Row for each answered row in report order: check box, row text, chosen answer.
	// Reuses the row's four stable IDs (`row_<label>`, `use_text_<label>`, `open_text_<label>`, `other_<label>`) and
	// shared `lbl_checked` so moving a row between `left` and `right` keeps the component map compact.
	const rightChildren: string[] = [];
	if (answeredRows.length > 0) {
		components.push({ id: "lbl_checked", component: "Text", text: "[x]" });
	}
	for (const item of answeredRows) {
		const label = item.row.label;
		sharedButton(`use_text_${label}`, "toggle", "lbl_checked", "default", rowContext(label), ext({ owner_rail_role: "check", owner_rail_checked: true }));
		components.push({ id: `open_text_${label}`, component: "Text", text: cardText(`[${label}] `, item.row), variant: "body", ...ext({ owner_rail_role: "row-text" }) });
		const ans = effectiveAnswer(item);
		components.push({ id: `other_${label}`, component: "Text", text: ans ? truncateTask(ans.text, CHIP_CHARS) : "", variant: "caption" });
		components.push({ id: `row_${label}`, component: "Row", align: "center", children: [`use_text_${label}`, `open_text_${label}`, `other_${label}`] });
		rightChildren.push(`row_${label}`);
	}
	if (hiddenAnswered.length > 0) {
		const labels = formatHiddenLabels(hiddenAnswered);
		const ansPrefix =
			hiddenAnswered.length === 1
				? `1 more answered row (${labels}) hidden to stay within the display limit;`
				: `${hiddenAnswered.length} more answered rows (${labels}) hidden to stay within the display limit;`;
		const ansNext =
			answeredRows.length === 0
				? "not in this Send. Close this view or wait for the next report."
				: group.locked
					? hiddenAnswered.length === 1
						? "it waits for the next report. Uncheck a row above to show it."
						: "they wait for the next report. Uncheck a row above to show them."
					: hiddenAnswered.length === 1
						? "not in this Send. Send visible answers or uncheck one above to show it."
						: "not in this Send. Send visible answers or uncheck one above to show them.";
		rightChildren.push("more_answered_note");
		components.push({
			id: "more_answered_note",
			component: "Text",
			text: `${ansPrefix} ${ansNext}`,
			variant: "caption",
		});
	}
	components.push({ id: "right", component: "Column", children: rightChildren });
	components.push({ id: "body", component: "Row", align: "start", children: ["left", "right"] });
	rootChildren.push("body");

	components.unshift({ id: "root", component: "Column", children: rootChildren, ...ext({ owner_rail_layout: "two-column" }) });

	const rowsModel: Record<string, unknown> = {};
	for (const item of fieldRows) {
		rowsModel[item.row.label] = { other: "" };
	}
	return {
		spec: { components, dataModel: { rows: rowsModel } },
		openRows,
		hiddenOpen,
		answeredRows,
		hiddenAnswered,
	};
}

function resolveSurfaceLayout(group: CoordinatorGroup): SurfaceLayout {
	const surfaceId = surfaceIdFor(group.address);
	const pending = Boolean(group.receiptPending);
	const openCount = pending ? 0 : group.rows.filter((item) => !isRowAnswered(item)).length;
	const answeredCount = pending ? 0 : group.rows.length - openCount;

	const full = buildRawSurfaceLayout(group, openCount, answeredCount);
	if (fitsStreamLimits(surfaceId, full.spec)) return full;

	const findBestCount = (
		loMin: number,
		hiMax: number,
		buildAt: (count: number) => SurfaceLayout,
	): { count: number; layout: SurfaceLayout } | null => {
		let lo = loMin;
		let hi = hiMax;
		let best: { count: number; layout: SurfaceLayout } | null = null;
		while (lo <= hi) {
			const mid = (lo + hi) >> 1;
			const candidate = buildAt(mid);
			if (fitsStreamLimits(surfaceId, candidate.spec)) {
				best = { count: mid, layout: candidate };
				lo = mid + 1;
			} else {
				hi = mid - 1;
			}
		}
		return best;
	};

	const minOpen = openCount > 0 ? 1 : 0;
	for (const textCap of [undefined, 2000, 400, 200]) {
		// Keep all answered rows while at least one open row fits.
		if (openCount > 0) {
			const openFit = findBestCount(1, openCount, (k) => buildRawSurfaceLayout(group, k, answeredCount, textCap));
			if (openFit) return openFit.layout;
		}
		// Fold tail answered rows first so at least `minOpen` open row stays visible (and keep total answered count in header).
		const answeredFit = findBestCount(0, answeredCount, (a) => buildRawSurfaceLayout(group, minOpen, a, textCap));
		if (answeredFit) {
			if (openCount > minOpen) {
				const moreOpen = findBestCount(minOpen, openCount, (k) => buildRawSurfaceLayout(group, k, answeredFit.count, textCap));
				if (moreOpen) return moreOpen.layout;
			}
			return answeredFit.layout;
		}
	}

	return buildRawSurfaceLayout(group, 0, 0, 200);
}

/**
 * Build the A2UI v1.0 component list and data model for one coordinator's two-column surface, bounded to the A2UI
 * stream limits (200 components, 65,536-byte frame).
 * `left` holds open rows stacked in report order; `right` holds answered rows. Only each open row's `use_text_<label>`
 * Button binds `other_<label>` (`/rows/<label>/other`, always `""` in the model); renderers keep unsent typed text by
 * `walkr_draftKey`. When a large state exceeds the component or byte budget, folding always leaves room for at least
 * one open row when any open row remains (folding tail answered rows first when needed while keeping the total
 * answered count visible), and Send carries only the visible answered rows.
 */
export function buildSurfaceSpec(group: CoordinatorGroup): SurfaceSpec {
	return resolveSurfaceLayout(group).spec;
}

/** Map of all currently rendered Button components on one coordinator surface and their bound literal/path contexts. */
export function renderedButtonSpecs(group: CoordinatorGroup): Map<string, RenderedButtonSpec> {
	const map = new Map<string, RenderedButtonSpec>();
	const { components } = buildSurfaceSpec(group);
	for (const comp of components) {
		if (comp.component !== "Button") continue;
		const event = (comp.action as { event?: { name?: unknown; context?: unknown } } | undefined)?.event;
		if (!event) continue;
		const name = event.name;
		if (typeof name !== "string" || !BUTTON_ACTIONS.has(name)) continue;
		const ctx = event.context && typeof event.context === "object" && !Array.isArray(event.context)
			? (event.context as Record<string, unknown>)
			: {};
		const literals: Record<string, string> = {};
		const drafts = new Set<string>();
		for (const [key, val] of Object.entries(ctx)) {
			if (typeof val === "string") {
				literals[key] = val;
			} else if (val && typeof val === "object" && "@path" in val && DRAFT_KEY_RE.test(key)) {
				drafts.add(key.slice(DRAFT_KEY_PREFIX.length));
			}
		}
		map.set(comp.id, { id: comp.id, name: name as ButtonActionName, literals, drafts });
	}
	return map;
}

/** Build the `createSurface` message batch for a client that does not yet have this surface. */
export function toCreateSurfaceMessages(group: CoordinatorGroup): unknown[] {
	return wrapCreateMessages(surfaceIdFor(group.address), buildSurfaceSpec(group));
}

/** Build `[deleteSurface, createSurface]` in one batch to replace a surface that a client already has. */
export function toReplaceSurfaceMessages(group: CoordinatorGroup): unknown[] {
	return wrapReplaceMessages(surfaceIdFor(group.address), buildSurfaceSpec(group));
}

/** Build `[updateComponents, updateDataModel]` for in-place choose, other, toggle, confirm, rank, status, and writer updates. */
export function toUpdateSurfaceMessages(group: CoordinatorGroup): unknown[] {
	return wrapUpdateMessages(surfaceIdFor(group.address), buildSurfaceSpec(group));
}

/** Build a minimal guaranteed-valid `createSurface` fallback if a surface ever fails validation with no prior usable view. */
export function toFallbackCreateSurfaceMessages(group: Pick<CoordinatorGroup, "address" | "revision" | "name" | "space" | "deciderStatus">): unknown[] {
	const surfaceId = surfaceIdFor(group.address);
	const components: A2uiComponent[] = [
		{ id: "root", component: "Column", children: ["header", "status_line", "body"], ...ext({ owner_rail_layout: "two-column" }) },
		{ id: "hdr_title", component: "Text", text: group.space || DEFAULT_TITLE, variant: "h4" },
		{ id: "hdr_coord", component: "Text", text: coordinatorHeading(group), variant: "caption" },
		{ id: "hdr_status", component: "Text", text: group.deciderStatus, variant: "caption" },
		{ id: "btn_close_lbl", component: "Text", text: "Close" },
		{
			id: "btn_close",
			component: "Button",
			child: "btn_close_lbl",
			variant: "default",
			action: { event: { name: "close", context: { targetCoordinator: group.address, targetRevision: group.revision } } },
		},
		{ id: "header", component: "Row", justify: "spaceBetween", align: "center", children: ["hdr_title", "hdr_coord", "hdr_status", "btn_close"] },
		{ id: "status_line", component: "Text", text: "The view exceeded the display limit and could not be drawn.", variant: "caption" },
		{ id: "left", component: "Column", children: [] },
		{ id: "right", component: "Column", children: [] },
		{ id: "body", component: "Row", align: "start", children: ["left", "right"] },
	];
	return wrapCreateMessages(surfaceId, { components, dataModel: { rows: {} } });
}

/** Build the `deleteSurface` message for one coordinator surface. */
export function toDeleteSurfaceMessages(surfaceId: string): unknown[] {
	return [
		{
			version: A2UI_VERSION,
			deleteSurface: {
				surfaceId,
			},
		},
	];
}
