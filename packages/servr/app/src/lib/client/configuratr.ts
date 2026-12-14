// The Configuratr reads and writes of the app page. The route chunk imports this module; the shell does not.
// The reads: GET /api/v1/configuratr/inventory and /api/v1/configuratr/explanations/<id> (packages/servr/api/openapi.json).
// The writes are the POST routes of the classic page (packages/servr/server/web/configuratr.js), with the same bodies:
// /api/configuratr/preview and /save ({file, key, entry?, value} and, for a save, the version of the preview),
// /api/configuratr/skills/preview and /skills/save ({changes, version}) and /api/configuratr/snapshot ({}). The server
// takes them on the local address only.
import { Schema } from 'effect';
import { getJson, postJson, type ApiError, type RequestOptions } from './http.ts';
import { decoder } from './schema.ts';

const Text = Schema.String;
const MaybeText = Schema.NullOr(Schema.String);
const Harness = Schema.Literals(['pi', 'claude', 'agy']);
const FileState = Schema.Literals(['ok', 'missing', 'not valid']);

export const ConfiguratrHostLink = Schema.Struct({ name: Text, url: Text });
export const ConfiguratrHostSnapshot = Schema.Struct({
	name: Text,
	slug: Text,
	state: Schema.Literals(['ok', 'missing', 'archived']),
	time: MaybeText
});
export const ConfiguratrModule = Schema.Struct({
	name: Text,
	title: Text,
	state: Text,
	kind: Text,
	installed: MaybeText,
	pinned: MaybeText,
	explain: Text
});
export const ConfiguratrGroup = Schema.Struct({ id: MaybeText, title: MaybeText, items: Schema.Array(ConfiguratrModule) });
export const ConfiguratrSettingsKey = Schema.Struct({ key: Text, value: Schema.Unknown, explain: Text });
export const ControlKind = Schema.Literals(['text', 'bool', 'int', 'choice', 'list', 'levels', 'read-only']);
export type ControlKind = typeof ControlKind.Type;
export const ConfiguratrControl = Schema.Struct({
	key: Text,
	explain: Text,
	kind: ControlKind,
	choices: Schema.optionalKey(Schema.Array(Text)),
	low: Schema.optionalKey(Schema.Int),
	high: Schema.optionalKey(Schema.Int)
});
export type ConfiguratrControl = typeof ConfiguratrControl.Type;
export const ConfiguratrSettingsFile = Schema.Struct({
	harness: Harness,
	label: Text,
	path: Text,
	state: FileState,
	keys: Schema.Array(ConfiguratrSettingsKey),
	compactModels: Schema.optionalKey(Schema.Int),
	controls: Schema.optionalKey(Schema.Array(ConfiguratrControl))
});
export type ConfiguratrSettingsFile = typeof ConfiguratrSettingsFile.Type;
const HarnessFlags = Schema.Struct({ claude: Schema.Boolean, pi: Schema.Boolean, agy: Schema.Boolean });
const HarnessNotes = Schema.Struct({
	claude: Schema.optionalKey(MaybeText),
	pi: Schema.optionalKey(MaybeText),
	agy: Schema.optionalKey(MaybeText)
});
export const ConfiguratrSkill = Schema.Struct({
	name: Text,
	description: Text,
	path: Text,
	explain: Text,
	links: HarnessFlags,
	locks: Schema.optionalKey(HarnessNotes),
	hints: Schema.optionalKey(HarnessNotes)
});
export type ConfiguratrSkill = typeof ConfiguratrSkill.Type;
export const ConfiguratrModelRow = Schema.Struct({
	source: Text,
	role: Text,
	harness: MaybeText,
	model: MaybeText,
	thinking: MaybeText,
	explain: Text
});
export const ConfiguratrHerdrEntry = Schema.Struct({ entry: Text, harness: MaybeText, model: MaybeText, thinking: MaybeText });
export type ConfiguratrHerdrEntry = typeof ConfiguratrHerdrEntry.Type;
export const ConfiguratrModelsFile = Schema.Struct({
	path: Text,
	state: FileState,
	current: Schema.optionalKey(Schema.Array(ConfiguratrHerdrEntry))
});
export const ConfiguratrExplanationName = Schema.Struct({ id: Text, name: Text, title: Text });
export const ConfiguratrChoices = Schema.Struct({
	levels: Schema.Array(Text),
	herdrRoles: Schema.Array(Text),
	herdrHarnesses: Schema.Array(Text),
	herdrSlots: Schema.Array(Text)
});
export type ConfiguratrChoices = typeof ConfiguratrChoices.Type;
export const ConfiguratrSnapshotButton = Schema.Struct({ slug: MaybeText, last: MaybeText, error: MaybeText });
export type ConfiguratrSnapshotButton = typeof ConfiguratrSnapshotButton.Type;

export const ConfiguratrInventory = Schema.Struct({
	edit: Schema.Boolean,
	host: Text,
	time: Text,
	note: Text,
	catalog: FileState,
	inventoryError: MaybeText,
	hosts: Schema.Array(Schema.Union([ConfiguratrHostSnapshot, ConfiguratrHostLink])),
	harnessLabels: Schema.Struct({ pi: Text, claude: Text, agy: Text }),
	groups: Schema.Array(ConfiguratrGroup),
	settings: Schema.Array(ConfiguratrSettingsFile),
	skills: Schema.Array(ConfiguratrSkill),
	models: Schema.Array(ConfiguratrModelRow),
	modelsFile: ConfiguratrModelsFile,
	explanations: Schema.Array(ConfiguratrExplanationName),
	choices: Schema.optionalKey(ConfiguratrChoices),
	skillsVersion: Schema.optionalKey(Text),
	skillsOff: Schema.optionalKey(MaybeText),
	snapshotButton: Schema.optionalKey(ConfiguratrSnapshotButton)
});
export type ConfiguratrInventory = typeof ConfiguratrInventory.Type;

export const ConfiguratrExplanation = Schema.Struct({
	id: Text,
	name: Text,
	title: Text,
	description: Text,
	when_on: Text,
	when_off: Text,
	needs: Text,
	docs: Text,
	guide: Text
});
export type ConfiguratrExplanation = typeof ConfiguratrExplanation.Type;

// A line of a diff of the review: ["+" or "-", text].
const DiffLine = Schema.Tuple([Text, Text]);
export type DiffLine = readonly [string, string];
export const SnapshotAnswer = Schema.Struct({
	ok: Schema.Boolean,
	slug: MaybeText,
	time: MaybeText,
	reason: MaybeText,
	configLine: MaybeText
});
export type SnapshotAnswer = typeof SnapshotAnswer.Type;
export const PreviewAnswer = Schema.Struct({
	path: Text,
	changed: Schema.Boolean,
	diff: Schema.Array(DiffLine),
	version: Schema.optionalKey(Text)
});
export const SaveAnswer = Schema.Struct({
	path: Text,
	changed: Schema.Boolean,
	diff: Schema.Array(DiffLine),
	backup: Schema.optionalKey(MaybeText),
	error: Schema.optionalKey(MaybeText),
	notDone: Schema.optionalKey(Schema.Array(Text)),
	failed: Schema.optionalKey(Schema.Array(Text)),
	snapshot: Schema.optionalKey(SnapshotAnswer)
});
export type SaveAnswer = typeof SaveAnswer.Type;

// The first read of the page. route-reads.json names the same URL, so the browser uses the preload of the server.
export const INVENTORY_PATH = '/api/v1/configuratr/inventory';
export const getConfiguratrInventory = (options?: RequestOptions) =>
	getJson(INVENTORY_PATH, decoder(ConfiguratrInventory), options);
export const getConfiguratrExplanation = (id: string, options?: RequestOptions) =>
	getJson(`/api/v1/configuratr/explanations/${encodeURIComponent(id)}`, decoder(ConfiguratrExplanation), options);

// ---------------------------------------------------------------------------
// The request bodies: the same as `change(form)` of configuratr.js
// ---------------------------------------------------------------------------
export type ChangeBody = { file: string; key: string; entry?: string; value: unknown };
export type SkillChange = { skill: string; harness: string; on: boolean };
export type EditKind = Exclude<ControlKind, 'read-only'>;

// The body of the edit control of one settings key. `raw` is the text of the field; a wrong type stays as typed and
// the server refuses it.
export function settingsBody(file: string, key: string, kind: EditKind, raw: string, entry = ''): ChangeBody {
	if (kind === 'levels') return { file, key, entry: entry.trim(), value: raw || null };
	if (kind === 'bool') return { file, key, value: raw === 'true' };
	if (kind === 'int') return { file, key, value: /^-?\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw };
	if (kind === 'list') return { file, key, value: raw.split('\n').map((line) => line.trim()).filter(Boolean) };
	return { file, key, value: raw };
}

export type HerdrFields = { role: string; slot: string; harness: string; model: string; thinking: string; action: string };

// The body of a Herdr form: a cell of a role and a harness, or a reviewer slot.
export function herdrBody(kind: 'cell' | 'slot', fields: HerdrFields): ChangeBody {
	const entry = kind === 'cell' ? `${fields.role}.${fields.harness}` : `slot.${fields.slot}`;
	if (fields.action === 'remove') return { file: 'herdr', key: 'roles', entry, value: null };
	const value: Record<string, string> = { model: fields.model.trim() };
	if (kind === 'slot') value.harness = fields.harness;
	if (fields.thinking) value.thinking = fields.thinking;
	return { file: 'herdr', key: 'roles', entry, value };
}

// The entry of the role table that a Herdr form names, for the fill of its model and thinking fields.
export function herdrCurrent(
	current: readonly ConfiguratrHerdrEntry[],
	kind: 'cell' | 'slot',
	fields: Pick<HerdrFields, 'role' | 'harness' | 'slot'>
): ConfiguratrHerdrEntry | undefined {
	const entry = kind === 'cell' ? `${fields.role}.${fields.harness}` : `slot.${fields.slot}`;
	return current.find((item) => item.entry === entry);
}

// ---------------------------------------------------------------------------
// The review: preview, then save with the version of the preview
// ---------------------------------------------------------------------------
export type Pending =
	| { action: 'save'; body: ChangeBody & { version: string } }
	| { action: 'skills/save'; body: { changes: SkillChange[]; version: string } };

// What the review dialog shows: the path, the diff lines and the note, and the save that Save sends (null: no Save).
export type ReviewView = { path: string; lines: readonly DiffLine[]; note: string; pending: Pending | null };

export const NOTES = {
	same: 'This value is already in the file. Nothing to save.',
	save: 'Save writes a backup copy beside the file, then the new file.',
	noBox: 'No box differs from the page. Nothing to review.',
	skills: 'Nothing changed yet. Save changes each row above; the Pi settings file gets a backup copy first.'
} as const;

const failed = (error: ApiError): ReviewView => ({ path: '', lines: [], note: error.message, pending: null });

export async function reviewChange(body: ChangeBody, options?: RequestOptions): Promise<ReviewView> {
	const preview = await postJson('/api/configuratr/preview', body, decoder(PreviewAnswer), options);
	if (!preview.ok) return failed(preview.error);
	const { path, changed, diff, version } = preview.value;
	if (!changed || version === undefined) return { path, lines: [], note: NOTES.same, pending: null };
	return { path, lines: diff, note: NOTES.save, pending: { action: 'save', body: { ...body, version } } };
}

export async function reviewSkills(
	changes: SkillChange[],
	version: string,
	options?: RequestOptions
): Promise<ReviewView> {
	if (changes.length === 0) return { path: '', lines: [], note: NOTES.noBox, pending: null };
	const body = { changes, version };
	const preview = await postJson('/api/configuratr/skills/preview', body, decoder(PreviewAnswer), options);
	if (!preview.ok) return failed(preview.error);
	return { path: preview.value.path, lines: preview.value.diff, note: NOTES.skills, pending: { action: 'skills/save', body } };
}

// The text of the result of a snapshot (the button, or the snapshot that a save made).
export function snapshotText(snap: SnapshotAnswer | undefined): string {
	if (!snap) return '';
	if (!snap.ok) return `The snapshot failed: ${snap.reason || 'no reason given'}`;
	const when = (snap.time || '').replace('T', ' ').replace('Z', ' UTC');
	return snap.configLine
		? `Snapshot saved ${when} as the new artifact ${snap.slug}. Add it to the servr config, so a save replaces it: ` +
				snap.configLine
		: `Snapshot saved ${when} (artifact ${snap.slug}).`;
}

// The note after a Save of the skills table: the rows that did not change as asked, and the changes that were not
// done after an error.
export function skillsNote(saved: SaveAnswer): string {
	const parts = [saved.error ? `Stopped: ${saved.error}` : 'Saved.'];
	if (saved.backup) parts.push(`Backup copy of the Pi settings: ${saved.backup}.`);
	if (saved.notDone?.length) parts.push(`Not done: ${saved.notDone.join('; ')}.`);
	if (saved.failed?.length) parts.push(`Not in the asked state now: ${saved.failed.join('; ')}.`);
	parts.push('A new session of the harness gets the change.');
	return parts.join(' ');
}

// Save: one POST with the body of the review, no retry. A refusal (for example 409, the file changed after the
// preview) gives the message of the server and keeps the pending save, so the form keeps its value.
export async function confirmSave(
	pending: Pending,
	options?: RequestOptions
): Promise<{ ok: true; view: ReviewView } | { ok: false; note: string }> {
	const saved = await postJson(`/api/configuratr/${pending.action}`, pending.body, decoder(SaveAnswer), options);
	if (!saved.ok) return { ok: false, note: saved.error.message };
	const value = saved.value;
	const said =
		pending.action === 'skills/save'
			? skillsNote(value)
			: value.backup
				? `Saved. Backup copy: ${value.backup}. A new session of the harness gets the change.`
				: 'Nothing changed.';
	const note = value.snapshot ? `${said} ${snapshotText(value.snapshot)}` : said;
	return { ok: true, view: { path: value.path, lines: value.diff, note, pending: null } };
}

// The snapshot button: the answer is the same JSON with 200 (the upload worked) and 502 (it failed).
export async function takeSnapshot(options?: RequestOptions): Promise<string> {
	const answer = await postJson('/api/configuratr/snapshot', {}, decoder(SnapshotAnswer), options);
	if (answer.ok) return snapshotText(answer.value);
	try {
		return snapshotText(decoder(SnapshotAnswer)(answer.error.body)) || answer.error.message;
	} catch {
		return answer.error.message;
	}
}
