// The state of the cells: one record for each cell that has more than its inventory value, and the operations on it.
// Both editors (the popover and the sheet) read the record and change it only through these operations. The page owns
// the order of the inventory reads and the shared notice (Configuratr.svelte).
//
// One draft is one entry; there is no batch. A draft keeps its value through each refusal of the server (400, 409) and
// each failed request, and it can save only after a new preview of that value.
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
import { findCell, matrixGroups, texts, withSavedEntry, type Cell, type Control, type Group, type RoleValue, type Write } from './matrix.ts';
import { toolsList, toolsOn } from './tools.ts';

// null: no entry (a key that is not set, or an entry to remove).
export type DraftValue = boolean | string | null | readonly string[] | RoleValue;
export type Draft = {
	cell: Cell;
	control: Control;
	write: Write;
	start: DraftValue;
	value: DraftValue;
	// The preview of this value, or null: a new value drops the preview of the old one.
	view: ReviewView | null;
};

const held = (cell: Cell) => (Array.isArray(cell.value) ? texts(cell.value) : null);

export function emptyRole(control: Control): RoleValue {
	const harness = control.kind !== 'role' ? '' : typeof control.harness === 'string' ? control.harness : control.harness[0];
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
	return { cell, control, write, start, value: start, view: null };
}

export const isChanged = (draft: Draft | null | undefined): boolean =>
	draft !== null && draft !== undefined && JSON.stringify(draft.value) !== JSON.stringify(draft.start);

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

function withValue(draft: Draft, value: DraftValue): Draft {
	// Erasing the last field of a new role restores the missing entry, not an empty model to save.
	if (draft.control.kind === 'role' && draft.start === null && JSON.stringify(value) === JSON.stringify(emptyRole(draft.control))) {
		value = null;
	}
	return { ...draft, value, view: null };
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

function entryBody(draft: Draft, write: Extract<Write, { to: 'entry' }>): ChangeBody {
	const body: ChangeBody = { file: write.file, key: write.key, value: bodyValue(draft) };
	return write.entry === undefined ? body : { ...body, entry: write.entry };
}

// ---------------------------------------------------------------------------
// The record of a cell
// ---------------------------------------------------------------------------
// The object identity of `confirmed` and `pending` tells whether a read started before or after them.
export type CellRecord = {
	id: string;
	name: string;
	write: Write;
	// The cell of the matrix that shows this record: for one entry of a `levels` value, the cell of the whole value. It
	// stays known when a later read locks that file and hides its controls.
	at: string;
	// The value that the server confirmed after the last read. `entry: null`: a skill, whose state only a read can tell.
	confirmed: { entry: ChangeBody | null } | null;
	draft: Draft | null;
	// read: only an inventory read that starts after this point can make the cell editable again.
	pending: { kind: 'preview' | 'save' | 'read' } | null;
	// The last save that did not work. refused: the server wrote nothing; partial: a skill change stopped half way;
	// unknown: no reliable answer, so the file can hold either value. `partial`: the note of an earlier partial change
	// that no save has completed since; the next read shows it again.
	failure: { kind: 'refused' | 'partial' | 'unknown'; note: string; partial?: string } | null;
};
export type CellRecords = Readonly<Record<string, CellRecord>>;

const partialNote = ({ failure }: CellRecord): string | undefined => (failure?.kind === 'partial' ? failure.note : failure?.partial);

// One change of a record. A record that says nothing more than the inventory goes away.
function change(records: CellRecords, record: CellRecord, next: Partial<CellRecord>): CellRecords {
	const { [record.id]: _, ...rest } = records;
	const done = { ...record, ...next };
	return done.confirmed || done.draft || done.pending || done.failure ? { ...rest, [record.id]: done } : rest;
}

function recordOf(records: CellRecords, { cell, write }: Draft): CellRecord {
	const child = write.to === 'entry' && write.file !== 'herdr' && write.entry !== undefined;
	return records[cell.id] ?? {
		id: cell.id, name: cell.name, write, at: child ? `setting:${write.file}:${write.key}` : cell.id,
		confirmed: null, draft: null, pending: null, failure: null
	};
}

// The rows of the page: the last inventory with each confirmed save that it does not hold yet.
export function shownGroups(data: ConfiguratrInventory, records: CellRecords): Group[] {
	const waiting: string[] = [];
	for (const { id, confirmed } of Object.values(records)) {
		if (confirmed?.entry) data = withSavedEntry(data, confirmed.entry);
		else if (confirmed) waiting.push(id);
	}
	return matrixGroups(data, waiting);
}

// What an editor shows for a record. idle: no draft; checking: the preview is on the way; ready: Save can send the
// preview; same: the file holds this value already; refused: the server refused the preview or the save.
export type Phase = 'idle' | 'checking' | 'ready' | 'same' | 'saving' | 'waiting' | 'refused' | 'unknown';
export function phaseOf(record: CellRecord | undefined): Phase {
	if (record?.pending?.kind === 'save') return 'saving';
	if (record?.pending?.kind === 'preview') return 'checking';
	if (record?.pending?.kind === 'read') {
		const kind = record.failure?.kind;
		return kind === 'unknown' ? kind : kind === 'refused' || record.draft?.view?.refused ? 'refused' : 'waiting';
	}
	const view = record?.draft?.view;
	return !view ? 'idle' : view.pending ? 'ready' : view.refused ? 'refused' : 'same';
}

// A cell takes no edit during its save, and after it until a read when the page does not know the file for sure: an
// edit back to the old value would look like no change, and the read would then drop it.
export const cellBusy = (record: CellRecord | undefined): boolean =>
	record?.pending?.kind === 'save' || record?.pending?.kind === 'read';

// A new value of `cell` (the cell as the page shows it now), or null: the cell takes no edit. The value of the file
// itself is no draft, so an undo cannot turn into an edit at the next read.
export function editCell(records: CellRecords, cell: Cell, value: DraftValue): CellRecords | null {
	const base = openDraft(cell);
	if (!base || cellBusy(records[cell.id])) return null;
	const draft = withValue(base, value);
	const record = recordOf(records, draft);
	return change(records, record, isChanged(draft) ? { draft, pending: { kind: 'preview' } } : { draft: null, pending: null });
}

// Cancel clears only the draft (with the preview of it). It cannot tell what the server wrote, and it cannot stop a save.
export function cancelDraft(records: CellRecords, id: string): CellRecords {
	const record = records[id];
	if (!record?.draft || record.pending?.kind === 'save') return records;
	return change(records, record, { draft: null, pending: record.pending?.kind === 'read' ? record.pending : null });
}

// The request of a preview. `skillsVersion`: the version token of the skills in the inventory of the page.
export function previewDraft(draft: Draft, skillsVersion: string, options?: RequestOptions): Promise<ReviewView> {
	const { write } = draft;
	return write.to === 'skill'
		? reviewSkills([{ skill: write.skill, harness: write.harness, on: draft.value === true }], skillsVersion, options)
		: reviewChange(entryBody(draft, write), options);
}

// The answer of a preview. It counts only for the draft that asked for it.
export function previewed(records: CellRecords, draft: Draft, view: ReviewView): CellRecords {
	const record = records[draft.cell.id];
	if (record?.draft !== draft || record.pending?.kind !== 'preview') return records;
	const { write } = draft;
	// No change: the file holds this value, so it is the confirmed one, also when the page showed another.
	return change(records, record, !view.pending && !view.refused && write.to === 'entry'
		? { draft: { ...draft, start: draft.value, view }, pending: null, confirmed: { entry: entryBody(draft, write) } }
		: { draft: { ...draft, view }, pending: null });
}

// The start of a save, or null: there is no preview of this value to send.
export function startSave(records: CellRecords, id: string): CellRecords | null {
	const record = records[id];
	return record?.draft?.view?.pending && !record.pending ? change(records, record, { pending: { kind: 'save' } }) : null;
}

export type SaveResult =
	| { ok: true; kind: SaveKind; note: string; entry: ChangeBody | null }
	| { ok: false; kind: 'refused' | 'unknown'; note: string };

// The request of a save: the body and the version of the preview.
export async function sendDraft(draft: Draft, options?: RequestOptions): Promise<SaveResult> {
	const pending = draft.view?.pending;
	if (!pending) return { ok: false, kind: 'refused', note: 'This value has no preview.' };
	const result = await confirmSave(pending, options);
	if (!result.ok) return { ok: false, kind: result.outcomeUnknown ? 'unknown' : 'refused', note: result.note };
	let entry: ChangeBody | null = null;
	if (pending.action === 'save') {
		const { version: _, ...body } = pending.body;
		entry = body;
	}
	return { ok: true, kind: result.kind, note: result.view.note, entry };
}

// The answer of a save. A failed one keeps the draft without its preview, and the cell waits for a read. A completed
// skill save gives no new skillsVersion, so that cell waits for a read too.
export function finishSave(records: CellRecords, id: string, result: SaveResult): CellRecords {
	const record = records[id];
	if (record?.pending?.kind !== 'save') return records;
	const { draft } = record;
	const { kind, note } = result;
	if (!result.ok) {
		return change(records, record, { draft: draft && { ...draft, view: null }, pending: { kind: 'read' }, failure: { kind: result.kind, note, partial: partialNote(record) } });
	}
	return change(records, record, {
		confirmed: { entry: result.entry },
		draft: null,
		pending: result.entry ? null : { kind: 'read' },
		failure: kind === 'partial' ? { kind, note } : kind === 'saved' ? null : record.failure
	});
}

// The start of an inventory read. Keep the answer: finishRead needs the records of this moment. A refused draft waits
// for the read, because the file can differ from the page.
export function startRead(records: CellRecords): CellRecords {
	return Object.values(records).reduce(
		(all, record) => (record.draft?.view?.refused && !record.pending ? change(all, record, { pending: { kind: 'read' } }) : all),
		records
	);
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

// The answer of a read. Each draft goes on the new values: it keeps its value and needs a new preview (`recheck`), or
// it goes away because the file holds its value now (`matches`: after an unknown save) or because the page cannot
// write the cell any more (`removed`). `atStart`: the records at the start of this read. It settles only what was there.
export function finishRead(records: CellRecords, atStart: CellRecords, data: ConfiguratrInventory) {
	const ready: string[] = [];
	const matches: string[] = [];
	const removed: Draft[] = [];
	const recheck: Draft[] = [];
	let next = records;
	for (const record of Object.values(records)) {
		const before = atStart[record.id];
		const confirmed = record.confirmed === before?.confirmed ? null : record.confirmed;
		const settled = record.pending === before?.pending && (record.failure?.kind !== 'unknown' || fileWasRead(data, record.write));
		if (cellBusy(record) && (record.pending?.kind === 'save' || !settled)) {
			next = change(next, record, { confirmed });
			continue;
		}
		ready.push(record.id);
		// A partial skill change stays marked until that cell saves.
		const partial = partialNote(record);
		next = change(next, record, { confirmed, pending: null, failure: partial === undefined ? null : { kind: 'partial', note: partial } });
	}
	const groups = shownGroups(data, next);
	for (const id of ready) {
		const { draft: old, failure } = records[id];
		const record = next[id];
		if (!old || !record) continue;
		const same = phaseOf(records[id]) === 'same'; // the file holds the value already: the draft is done, not removed
		const base = same ? null : openDraft(findCell(groups, id));
		const draft = base && withValue(base, old.value);
		if (draft && isChanged(draft)) {
			recheck.push(draft);
			next = change(next, record, { draft, pending: { kind: 'preview' } });
			continue;
		}
		if (draft && failure?.kind === 'unknown') matches.push(id);
		if (!draft && !same && isChanged(old)) removed.push(old);
		next = change(next, record, { draft: null });
	}
	return { records: next, recheck, removed, matches };
}

// A removed draft with its value, so the owner can enter it again.
export function draftText(draft: Draft): string {
	const value = bodyValue(draft);
	return `${draft.cell.name} (${typeof value === 'boolean' ? (value ? 'ON' : 'OFF') : value === null ? 'remove' : JSON.stringify(value)})`;
}
