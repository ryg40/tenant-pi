// The draft of one cell: the value that the owner picked, its preview and its save. One draft is one entry; there is no
// batch. A draft keeps its value through each refusal of the server (400, 409) and each failed request, and it can save
// only after a new preview of that value.
import {
	confirmSave,
	reviewChange,
	reviewSkills,
	type ChangeBody,
	type ConfiguratrInventory,
	type ReviewView,
	type SaveKind
} from '../client/configuratr.ts';
import type { RequestOptions } from '../client/http.ts';
import { findCell, texts, type Cell, type Control, type Group, type RoleValue, type Write } from './matrix.ts';
import { toolsList, toolsOn } from './tools.ts';

// null: no entry (a key that is not set, or an entry to remove).
export type DraftValue = boolean | string | null | readonly string[] | RoleValue;
export type Draft = {
	cell: Cell;
	control: Control;
	write: Write;
	start: DraftValue;
	value: DraftValue;
	// idle: the value of the file; checking: the preview is on the way; ready: Save can send `view.pending`; same: the
	// file holds this value already; refused: the preview failed or the server refused the save; unknown: no reliable save answer.
	phase: 'idle' | 'checking' | 'ready' | 'same' | 'saving' | 'refused' | 'unknown';
	view: ReviewView | null;
};

const held = (cell: Cell) => (Array.isArray(cell.value) ? texts(cell.value) : null);

export function emptyRole(control: Control): RoleValue {
	const harness = control.kind === 'role' && typeof control.harness !== 'string' ? control.harness[0] : '';
	return { harness, model: '', thinking: '' };
}

function startValue(cell: Cell, control: Control): DraftValue {
	const { value } = cell;
	switch (control.kind) {
		case 'switch':
			return typeof value === 'boolean' ? value : null;
		case 'number':
			return typeof value === 'number' ? String(value) : '';
		case 'text':
			return typeof value === 'string' ? value : '';
		case 'choice':
			return typeof value === 'string' ? value : null;
		case 'tools':
			return toolsOn(held(cell));
		case 'list':
			return texts(value);
		case 'role':
			return value as RoleValue | null;
		case 'levels':
			return null;
	}
}

// The draft of a cell at the value of the file, or null: a locked cell and a cell with no function ("n/a") have none,
// so no save can start there.
export function openDraft(cell: Cell | null): Draft | null {
	if (cell?.access.kind !== 'edit') return null;
	const { control, write } = cell.access;
	const start = startValue(cell, control);
	return { cell, control, write, start, value: start, phase: 'idle', view: null };
}

export const isChanged = (draft: Draft | null | undefined): boolean =>
	draft !== null && draft !== undefined && JSON.stringify(draft.value) !== JSON.stringify(draft.start);

// Cancel can discard the proposed value. It cannot tell us what the server wrote.
export type UnknownSave = { id: string; matrixId: string; name: string; write: Write; note: string };
export type CellEdits = Readonly<Record<string, { draft?: Draft; unknown?: UnknownSave }>>;

export function dropDraft(cells: CellEdits, id: string): CellEdits {
	const { [id]: old, ...rest } = cells;
	return old?.unknown ? { ...rest, [id]: { unknown: old.unknown } } : rest;
}

export function putDraft(cells: CellEdits, draft: Draft): CellEdits {
	const { id, name } = draft.cell;
	if (draft.phase === 'unknown' && draft.view) {
		// Keep the parent of a nested level even if a later read locks that file and hides its controls.
		const { write } = draft;
		const matrixId = write.to === 'entry' && write.file !== 'herdr' && write.entry !== undefined
			? `setting:${write.file}:${write.key}` : id;
		return { ...cells, [id]: { draft, unknown: { id, matrixId, name, write, note: draft.view.note } } };
	}
	return { ...cells, [id]: { ...cells[id], draft } };
}

// A successful inventory request can still report a missing or unreadable file.
function fileWasRead(data: ConfiguratrInventory, write: Write): boolean {
	const valid = (file: string) => data.settings.some((block) => block.harness === file && block.state === 'ok');
	if (write.to === 'skill') {
		const skill = data.skills.find((item) => item.path === write.skill);
		return !!data.skillsVersion && skill?.locks?.[write.harness] !== undefined && (write.harness !== 'pi' || valid('pi'));
	}
	return write.file === 'herdr' ? data.modelsFile.state === 'ok' : valid(write.file);
}

// A read started before a lost save answer cannot resolve it. Cancel preserves the identity of the unknown save.
export function afterRead(cells: CellEdits, atStart: CellEdits, data: ConfiguratrInventory): CellEdits {
	const next = { ...cells };
	for (const [id, { draft, unknown }] of Object.entries(cells)) {
		if (!unknown || atStart[id]?.unknown !== unknown || !fileWasRead(data, unknown.write)) continue;
		if (draft) next[id] = { draft };
		else delete next[id];
	}
	return next;
}

// The file can differ after a failed request or a no-change preview. Reload holds these cells by ID,
// not by draft: Cancel can remove the draft while the read is still in flight.
export function holdForRead(held: Set<string>, drafts: readonly Draft[]) {
	for (const draft of drafts) {
		if (draft.phase === 'refused' || draft.phase === 'same') held.add(draft.cell.id);
	}
}

export const cellBusy = (id: string, cells: CellEdits, held: ReadonlySet<string>) =>
	!!cells[id]?.unknown || held.has(id) || cells[id]?.draft?.phase === 'saving';

// Opening a popover can show the old value while the control is disabled. Do not accept it as an edit.
export function editDraft(cell: Cell, value: DraftValue, cells: CellEdits, held: ReadonlySet<string>): Draft | null {
	if (cellBusy(cell.id, cells, held)) return null;
	const base = cells[cell.id]?.draft ?? openDraft(cell);
	return base ? withValue(base, value) : null;
}

// The short value of a draft in its cell. A list and the levels keep the count of the file: the sheet shows their drafts.
export function draftValue({ cell, control, value }: Draft): Pick<Cell, 'text' | 'unit'> {
	switch (control.kind) {
		case 'switch':
			return { text: value === true ? 'ON' : 'OFF', unit: '' };
		case 'tools':
			return { text: `${(value as readonly string[]).length}/${control.options.length}`, unit: cell.unit };
		case 'choice':
		case 'number':
		case 'text':
			return { text: String(value ?? '') || 'unset', unit: '' };
		case 'role': {
			const role = value as RoleValue | null;
			return { text: role ? role.model || 'no model' : 'unset', unit: role?.thinking ?? '' };
		}
		default:
			return cell;
	}
}

// A new value drops the preview of the old one: Save waits for the preview of this value.
export function withValue(draft: Draft, value: DraftValue): Draft {
	// Erasing the last field of a new role restores the missing entry, not an empty model to save.
	if (draft.control.kind === 'role' && draft.start === null && JSON.stringify(value) === JSON.stringify(emptyRole(draft.control))) {
		value = null;
	}
	const next: Draft = { ...draft, value, view: null };
	return { ...next, phase: isChanged(next) ? 'checking' : 'idle' };
}

// Reapply the edit to the new inventory, or drop it if the cell no longer accepts edits.
export function refreshDraft(draft: Draft, groups: readonly Group[]): Draft | null {
	const fresh = openDraft(findCell(groups, draft.cell.id));
	return fresh && withValue(fresh, draft.value);
}

// The value in the request. A wrong number stays as typed, so the server refuses it with its reason.
function bodyValue(draft: Draft): unknown {
	const { control, value } = draft;
	if (control.kind === 'number' && typeof value === 'string') return /^-?\d+$/.test(value.trim()) ? Number(value) : value;
	if (control.kind === 'text' && typeof value === 'string') return value.trim();
	if (control.kind === 'tools') return toolsList(held(draft.cell), value as readonly string[]);
	if (control.kind === 'role' && value !== null) {
		const { harness, model, thinking } = value as RoleValue;
		return { ...(typeof control.harness === 'string' ? {} : { harness }), model: model.trim(), ...(thinking ? { thinking } : {}) };
	}
	return value;
}

// The preview of the draft. `skillsVersion`: the version token of the skills in the inventory of the page.
export async function checkDraft(draft: Draft, skillsVersion: string, options?: RequestOptions): Promise<Draft> {
	const { write } = draft;
	let view: ReviewView;
	if (write.to === 'skill') {
		view = await reviewSkills([{ skill: write.skill, harness: write.harness, on: draft.value === true }], skillsVersion, options);
	} else {
		const body: ChangeBody = { file: write.file, key: write.key, value: bodyValue(draft) };
		if (write.entry !== undefined) body.entry = write.entry;
		view = await reviewChange(body, options);
	}
	return { ...draft, view, phase: view.pending ? 'ready' : view.refused ? 'refused' : 'same' };
}

type SaveReport = { kind: SaveKind; note: string };
export type SaveNotices = {
	latest: (SaveReport & { id: string }) | null;
	failures: Readonly<Record<string, string>>;
};

// Only the latest request owns the shared notice. Each failure stays on its cell until that cell succeeds.
export function reportSave(current: SaveNotices, id: string, { kind, note }: SaveReport, latest: boolean): SaveNotices {
	const failures = { ...current.failures };
	if (kind === 'partial') failures[id] = note;
	else if (kind === 'saved') delete failures[id];
	return { latest: latest ? { id, kind, note } : current.latest, failures };
}

export const savedCell = ({ latest }: SaveNotices) => latest?.kind === 'saved' ? latest : null;

// The save of the preview. A refusal gives the draft with its value and no pending save: a retry needs a new preview.
export async function saveDraft(
	draft: Draft,
	options?: RequestOptions
): Promise<({ ok: true; entry: ChangeBody | null } & SaveReport) | { ok: false; draft: Draft }> {
	const pending = draft.view?.pending;
	if (!pending) return { ok: false, draft };
	const result = await confirmSave(pending, options);
	if (result.ok) {
		return { ok: true, kind: result.kind, note: result.view.note, entry: pending.action === 'save' ? pending.body : null };
	}
	const view: ReviewView = { path: '', lines: [], note: result.note, pending: null, refused: !result.outcomeUnknown };
	return { ok: false, draft: { ...draft, view, phase: result.outcomeUnknown ? 'unknown' : 'refused' } };
}
