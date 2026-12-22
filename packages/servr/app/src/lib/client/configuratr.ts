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
// A harness of the edition of the server: the answer names them in `harnesses`, so this module lists none.
const Harness = Text;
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
// One entry for each harness of the edition.
const HarnessFlags = Schema.Record(Harness, Schema.Boolean);
const HarnessNotes = Schema.Record(Harness, MaybeText);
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
// A harness of the edition, in the order of the columns: its short label, and for a role cell of the Herdr table the
// thinking levels that Herdr runs as given and the level that it runs a lower one as (null: it refuses a lower one).
export const ConfiguratrHarness = Schema.Struct({ id: Harness, short: Text, levels: Schema.Array(Text), lowest: MaybeText });
export type ConfiguratrHarness = typeof ConfiguratrHarness.Type;

export const ConfiguratrInventory = Schema.Struct({
	edit: Schema.Boolean,
	host: Text,
	time: Text,
	note: Text,
	catalog: FileState,
	inventoryError: MaybeText,
	hosts: Schema.Array(Schema.Union([ConfiguratrHostSnapshot, ConfiguratrHostLink])),
	harnessLabels: Schema.Record(Harness, Text),
	harnesses: Schema.Array(ConfiguratrHarness),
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

// ---------------------------------------------------------------------------
// The review: preview, then save with the version of the preview
// ---------------------------------------------------------------------------
export type Pending =
	| { action: 'save'; body: ChangeBody & { version: string } }
	| { action: 'skills/save'; body: { changes: SkillChange[]; version: string } };

// What the review shows: the path, the diff lines and the note, and the save that Save sends (null: no Save). `refused`:
// the server or the network refused the preview, and the note says why.
export type ReviewView = {
	path: string;
	lines: readonly DiffLine[];
	note: string;
	pending: Pending | null;
	refused?: boolean;
};

export const NOTES = {
	same: 'This value is already in the file. Nothing to save.',
	save: 'Save writes a backup copy beside the file, then the new file.',
	noBox: 'No box differs from the page. Nothing to review.',
	skills: 'Nothing changed yet. The Pi settings file gets a backup copy before a change.'
} as const;

const failed = (error: ApiError): ReviewView => ({ path: '', lines: [], note: error.message, pending: null, refused: true });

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

// A skill save can return 200 after a failed step or a failed check of the requested state.
export type SaveKind = 'saved' | 'partial' | 'unchanged';

function skillsNote(saved: SaveAnswer, kind: SaveKind): string {
	const parts = [kind === 'saved' ? 'Saved.' : kind === 'partial' ? 'Skill change incomplete.' : 'Nothing changed.'];
	if (saved.error) parts.push(`Stopped: ${saved.error}`);
	if (saved.backup) parts.push(`Backup copy of the Pi settings: ${saved.backup}.`);
	if (saved.notDone?.length) parts.push(`Not done: ${saved.notDone.join('; ')}.`);
	if (saved.failed?.length) parts.push(`Not in the asked state now: ${saved.failed.join('; ')}.`);
	if (kind === 'saved') parts.push('A new session of the harness gets the change.');
	return parts.join(' ');
}

// Save sends the previewed body once. A refusal keeps the draft but needs a new preview.
// A completed request (ok) has a separate result (kind): only 'saved' confirms a change.
export async function confirmSave(
	pending: Pending,
	options?: RequestOptions
): Promise<{ ok: true; kind: SaveKind; view: ReviewView } | { ok: false; note: string; outcomeUnknown?: true }> {
	const saved = await postJson(`/api/configuratr/${pending.action}`, pending.body, decoder(SaveAnswer), options);
	if (!saved.ok) {
		// The server may have written the file before the response failed.
		const { kind, status, message } = saved.error;
		if (kind === 'network' || kind === 'decode' || (status !== undefined && status >= 500 && status < 600)) {
			return { ok: false, outcomeUnknown: true, note: 'Save result unknown: Reload to read the file.' };
		}
		return { ok: false, note: message };
	}
	const value = saved.value;
	const skill = pending.action === 'skills/save';
	const partial = skill && (value.error != null || value.notDone?.length || value.failed?.length);
	const kind = partial ? 'partial' : value.changed ? 'saved' : 'unchanged';
	const said = skill
		? skillsNote(value, kind)
		: kind === 'saved'
			? `Saved.${value.backup ? ` Backup copy: ${value.backup}.` : ''} A new session of the harness gets the change.`
			: 'Nothing changed.';
	const note = value.snapshot ? `${said} ${snapshotText(value.snapshot)}` : said;
	return { ok: true, kind, view: { path: value.path, lines: value.diff, note, pending: null } };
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
