// The rows of the Configuratr matrix, from the inventory answer: one row for each function, one cell for each harness
// of the edition (`harnesses` of the answer, in the order of the columns). A row that no harness of the edition has stays
// out.
// A cell has a write (`access.kind` is 'edit') or a lock with its reason, never both; a draft starts only from a write
// (drafts.ts), so a locked cell can send no save. null in `cells`: the harness does not have the function ("n/a").
//
// Where a lock becomes a control: settingAccess (the kinds of the server; a key of the kind 'read-only' is locked),
// skillAccess (the lock notes of the server) and moduleAccess (each module is locked).
import type {
	ChangeBody,
	ConfiguratrControl,
	ConfiguratrHerdrEntry,
	ConfiguratrInventory,
	ConfiguratrSettingsFile,
	ConfiguratrSkill
} from '../client/configuratr.ts';
import { canEnableTool, toolOptions, toolsOn } from './tools.ts';

// A harness of the edition: an id of `harnesses` of the answer.
export type Harness = string;

export type RoleValue = { harness: string; model: string; thinking: string };
export type Control =
	| { kind: 'switch' }
	| { kind: 'choice'; options: readonly string[] }
	| { kind: 'number'; low?: number; high?: number; placeholder?: string }
	| { kind: 'text' }
	| { kind: 'tools'; options: readonly string[]; locked: readonly string[] }
	| { kind: 'list' }
	// One entry for each model: the sheet makes a cell with a choice for each entry (levelCell).
	| { kind: 'levels'; options: readonly string[] }
	// A role fixes the harness. A reviewer slot offers a choice of harnesses.
	| { kind: 'role'; levels: readonly string[]; harness: string | readonly string[] };
export type Write =
	| { to: 'entry'; file: string; key: string; entry?: string }
	| { to: 'skill'; skill: string; harness: Harness };
export type Access = { kind: 'edit'; control: Control; write: Write } | { kind: 'lock'; reason: string };

export type Cell = {
	id: string;
	// The harness (or "All harnesses"), and the function with the harness, for a label.
	who: string;
	name: string;
	// The file and the key, or the note of a skill cell.
	where: string;
	value: unknown;
	text: string;
	unit: string;
	look: 'on' | 'off' | 'value' | 'none';
	access: Access;
};
export type Section = 'settings' | 'skills' | 'models' | 'modules';
export type Row = {
	id: string;
	label: string;
	section: Section;
	path: string;
	description: string;
	// One entry for each harness of the edition, in the order of the columns.
	cells: Record<Harness, Cell | null>;
	// One value for all harnesses (a module, a reviewer slot): it takes each harness column.
	shared: Cell | null;
	differs: boolean;
	facts: readonly (readonly [string, string])[];
	explain: readonly string[];
	raw: unknown;
};
export type Group = { id: string; title: string; note: string; sub: boolean; rows: Row[] };

export const LOCKS = {
	local: 'Edits work only on the local address of Servr.',
	code: 'This key names code that the harness loads at its next start. This page does not write it.',
	noControl: 'This page has no control for this key.',
	module: 'The installer of the kit turns a module on or off. This page has no write for it.',
	noState: 'The server gave no state for this cell.'
} as const;

const lock = (reason: string): Access => ({ kind: 'lock', reason });
// One value for each harness of the edition, in the order of the columns.
const eachHarness = <T>(data: ConfiguratrInventory, value: (harness: Harness) => T): Record<Harness, T> =>
	Object.fromEntries(data.harnesses.map(({ id }) => [id, value(id)]));
export const cellsOf = (row: Row): Cell[] =>
	row.shared ? [row.shared] : Object.values(row.cells).filter((cell) => cell !== null);
export const isReadOnly = (row: Row): boolean => cellsOf(row).every((cell) => cell.access.kind === 'lock');
export const texts = (value: unknown): string[] =>
	Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
export const entriesOf = (value: unknown): [string, unknown][] =>
	value !== null && typeof value === 'object' && !Array.isArray(value) ? Object.entries(value) : [];
const heldTools = (value: unknown) => (Array.isArray(value) ? texts(value) : null);

// ---------------------------------------------------------------------------
// The settings
// ---------------------------------------------------------------------------
// `keys`: the key of the row in the settings file of each harness that has it. A harness outside the edition has no
// file in the answer, so its key gives no cell.
type SettingRow = { id: string; label: string; keys: Partial<Record<Harness, string>>; compare?: (value: string) => string };
// `compare`: the common meaning of a value, so two different meanings are a difference. A model name has none: each
// harness has its own names.
// Pi has no color-blind and no ANSI variant of a theme, and it calls the theme of the system `system`, not `auto`.
const themeOf = (value: string) => (value === 'system' ? 'auto' : value.replace(/-(daltonized|ansi)$/, ''));
const SETTING_ROWS: readonly SettingRow[] = [
	{ id: 'model', label: 'model / defaultModel', keys: { pi: 'defaultModel', claude: 'model', agy: 'model' } },
	{ id: 'defaultProvider', label: 'defaultProvider', keys: { pi: 'defaultProvider' } },
	{ id: 'theme', label: 'theme', keys: { pi: 'theme', claude: 'theme' }, compare: themeOf },
	{ id: 'defaultThinkingLevel', label: 'defaultThinkingLevel', keys: { pi: 'defaultThinkingLevel' } },
	{ id: 'alwaysThinkingEnabled', label: 'alwaysThinkingEnabled', keys: { claude: 'alwaysThinkingEnabled' } },
	{ id: 'showTurnDuration', label: 'showTurnDuration', keys: { claude: 'showTurnDuration' } },
	{ id: 'autoCompactWindow', label: 'autoCompactWindow', keys: { claude: 'autoCompactWindow' } },
	{ id: 'defaultTools', label: 'defaultTools', keys: { pi: 'defaultTools' } },
	{ id: 'enabledModels', label: 'enabledModels', keys: { pi: 'enabledModels' } },
	{ id: 'modelThinkingLevels', label: 'modelThinkingLevels', keys: { pi: 'modelThinkingLevels' } },
	{ id: 'packages', label: 'packages / enabledPlugins', keys: { pi: 'packages', claude: 'enabledPlugins' } },
	{ id: 'extensions', label: 'extensions', keys: { pi: 'extensions' } },
	{ id: 'skills', label: 'skills (raw list)', keys: { pi: 'skills' } }
];
// The keys that name code (READ_ONLY of server/configuratr_page.py). Another read-only key gets a neutral reason.
const CODE_KEYS: readonly string[] = ['packages', 'extensions', 'skills', 'enabledPlugins'];
const UNITS: Record<string, string> = {
	enabledModels: 'model',
	modelThinkingLevels: 'level',
	packages: 'package',
	enabledPlugins: 'plugin'
};

const shortNumber = (value: number): string =>
	value && value % 1e6 === 0 ? `${value / 1e6}M` : value && value % 1000 === 0 ? `${value / 1000}k` : String(value);

// The short text of a value: never JSON. A list or an object shows its count; the sheet shows its items.
function shortValue(key: string, value: unknown): Pick<Cell, 'text' | 'unit' | 'look'> {
	if (key === 'defaultTools') {
		const held = heldTools(value);
		return { text: `${toolsOn(held).length}/${toolOptions(held).length}`, unit: 'tools', look: 'value' };
	}
	if (value === null || value === undefined) return { text: 'unset', unit: '', look: 'none' };
	if (typeof value === 'boolean') return { text: value ? 'ON' : 'OFF', unit: '', look: value ? 'on' : 'off' };
	if (typeof value === 'number') return { text: shortNumber(value), unit: '', look: 'value' };
	if (typeof value === 'object') {
		const count = Array.isArray(value) ? value.length : entriesOf(value).filter(([, item]) => item !== false).length;
		return { text: String(count), unit: `${UNITS[key] ?? 'item'}${count === 1 ? '' : 's'}`, look: 'value' };
	}
	return { text: String(value), unit: '', look: 'value' };
}

function controlOf(control: ConfiguratrControl, value: unknown, levels: readonly string[]): Control | null {
	switch (control.kind) {
		case 'bool':
			return { kind: 'switch' };
		case 'choice': {
			// A value of the file outside the list stays a choice.
			const options = control.choices ?? [];
			return { kind: 'choice', options: typeof value === 'string' && !options.includes(value) ? [...options, value] : options };
		}
		case 'int':
			// Claude Code can hold 'auto'. This server only accepts a replacement number.
			return { kind: 'number', low: control.low, high: control.high, placeholder: value === 'auto' ? value : undefined };
		case 'text':
			return { kind: 'text' };
		case 'list': {
			if (control.key !== 'defaultTools') return { kind: 'list' };
			const held = heldTools(value);
			const options = toolOptions(held);
			return { kind: 'tools', options, locked: options.filter((name) => !canEnableTool(held, name)) };
		}
		case 'levels':
			return { kind: 'levels', options: levels };
		case 'read-only':
			return null;
	}
}

function settingAccess(
	data: ConfiguratrInventory,
	file: ConfiguratrSettingsFile,
	key: string,
	control: ConfiguratrControl | undefined,
	value: unknown
): Access {
	if (!data.edit || !file.controls) return lock(LOCKS.local);
	if (file.state !== 'ok') return lock(`The file ${file.path} is ${file.state}.`);
	const found = control ? controlOf(control, value, data.choices?.levels ?? []) : null;
	if (!control || !found) return lock(CODE_KEYS.includes(key) ? LOCKS.code : LOCKS.noControl);
	return { kind: 'edit', control: found, write: { to: 'entry', file: file.harness, key: control.key } };
}

function settingRows(data: ConfiguratrInventory): Row[] {
	const files = new Map(data.settings.map((file) => [file.harness, file]));
	const named = new Set(SETTING_ROWS.flatMap((row) => Object.entries(row.keys).map(([harness, key]) => `${harness}.${key}`)));
	// A key that a later server adds gets its own row.
	const more = data.settings.flatMap((file) =>
		[...new Set([...(file.controls ?? []), ...file.keys].map((row) => row.key))]
			.filter((key) => !named.has(`${file.harness}.${key}`))
			.map((key): SettingRow => ({ id: `${file.harness}.${key}`, label: key, keys: { [file.harness]: key } }))
	);
	return [...SETTING_ROWS, ...more].map((spec): Row => {
		const explain: string[] = [];
		const raw: Record<string, unknown> = {};
		const cell = (harness: Harness): Cell | null => {
			const key = spec.keys[harness];
			const file = files.get(harness);
			if (!key || !file) return null;
			const control = file.controls?.find((one) => one.key === key);
			const held = file.keys.find((one) => one.key === key);
			// The controls name each key that the server knows. The public answer has none: a missing key is unset there.
			if (file.controls && !control && !held) return null;
			// Pi filters out non-string tools. A present but malformed key selects none, not the defaults.
			const value = key === 'defaultTools' && held ? texts(held.value) : (held?.value ?? null);
			const about = held?.explain ?? control?.explain;
			if (about && !explain.includes(about)) explain.push(about);
			if (held) raw[`${file.path}: ${key}`] = held.value;
			return {
				id: `setting:${harness}:${key}`,
				who: file.label,
				name: `${key} for ${file.label}`,
				where: `${file.path}: ${key}`,
				value,
				...shortValue(key, value),
				access: settingAccess(data, file, key, control, value)
			};
		};
		const cells = eachHarness(data, cell);
		const set = Object.values(cells).filter((one) => one !== null && one.look !== 'none');
		const own = Object.keys(spec.keys).map((harness) => files.get(harness)?.compactModels).find(Boolean);
		return {
			id: `setting:${spec.id}`,
			label: spec.label,
			section: 'settings',
			path: '',
			description:
				spec.id === 'autoCompactWindow' && own
					? `A model with its own modelSettings.<model>.autoCompactWindow keeps that value. Models with their own value: ${own}.`
					: '',
			cells,
			shared: null,
			differs: !!spec.compare && new Set(set.map((one) => spec.compare?.(one?.text ?? ''))).size > 1,
			facts: [],
			explain,
			raw
		};
	}).filter((row) => Object.values(row.cells).some((cell) => cell !== null));
}

// ---------------------------------------------------------------------------
// The skills
// ---------------------------------------------------------------------------
function skillAccess(data: ConfiguratrInventory, skill: ConfiguratrSkill, harness: Harness): Access {
	if (!data.edit) return lock(LOCKS.local);
	// A cell that the lock notes do not name has no state.
	const note = harness in (skill.locks ?? {}) ? skill.locks?.[harness] : LOCKS.noState;
	if (note || !data.skillsVersion) return lock(note || LOCKS.noState);
	return { kind: 'edit', control: { kind: 'switch' }, write: { to: 'skill', skill: skill.path, harness } };
}

function skillRow(data: ConfiguratrInventory, skill: ConfiguratrSkill, waiting: readonly string[]): Row {
	const id = (harness: Harness) => `skill:${skill.path}:${harness}`;
	const links = eachHarness(data, (harness) => (waiting.includes(id(harness)) ? null : (skill.links[harness] ?? false)));
	const cell = (harness: Harness): Cell => {
		const value = links[harness];
		return {
			id: id(harness),
			who: data.harnessLabels[harness],
			name: `${skill.name} for ${data.harnessLabels[harness]}`,
			where: value === null ? '' : skill.hints?.[harness] ?? '',
			value,
			...shortValue('', value ?? 'pending'),
			access: value === null ? lock('Reload the inventory before you edit this skill again.') : skillAccess(data, skill, harness)
		};
	};
	return {
		id: `skill:${skill.path}`,
		label: skill.name,
		section: 'skills',
		path: skill.path,
		description: skill.description,
		cells: eachHarness(data, cell),
		shared: null,
		differs: new Set(Object.values(links).filter((value) => value !== null)).size > 1,
		facts: [],
		explain: [skill.explain],
		raw: { path: skill.path, links }
	};
}

// ---------------------------------------------------------------------------
// The Herdr role models
// ---------------------------------------------------------------------------
// The entries of the role table. The public answer has only the rows of the model table, with the harness label.
function herdrEntries(data: ConfiguratrInventory): readonly ConfiguratrHerdrEntry[] {
	if (data.modelsFile.current) return data.modelsFile.current;
	const harnessOf = (label: string | null) => data.harnesses.find(({ id }) => data.harnessLabels[id] === label)?.id ?? label;
	return data.models.flatMap((row) => {
		const harness = harnessOf(row.harness);
		const slot = /^reviewer slot (.+)$/.exec(row.role)?.[1];
		const entry = slot ? `slot.${slot}` : `${row.role}.${harness}`;
		return row.source.startsWith('Herdr') ? [{ entry, harness, model: row.model, thinking: row.thinking }] : [];
	});
}

function roleRows(data: ConfiguratrInventory): Row[] {
	const file = data.modelsFile;
	const entries = new Map(herdrEntries(data).map((entry) => [entry.entry, entry]));
	const choices = data.choices;
	// The guide of the server for its rows, or without a row the Herdr guide of the catalog.
	const guide = data.models.find((one) => one.source.startsWith('Herdr'))?.explain
		?? data.explanations.find(({ id }) => id.startsWith('x-herdr'))?.id;
	const cell = (entry: string, who: string, slot: boolean, known: boolean): Cell => {
		const held = entries.get(entry);
		// The entry of a role names its harness. The file and the answer hold it only for a slot.
		const fixed = entry.slice(entry.lastIndexOf('.') + 1);
		const access: Access =
			!data.edit || !choices
				? lock(LOCKS.local)
				: file.state !== 'ok'
					? lock(`The file ${file.path} is ${file.state}.`)
					: !known
						? lock('This page writes only the roles and the harnesses of the Herdr skill.')
						: {
								kind: 'edit',
								control: { kind: 'role', levels: choices.levels, harness: slot ? choices.herdrHarnesses : fixed },
								write: { to: 'entry', file: 'herdr', key: 'roles', entry }
							};
		const label = slot && held?.harness ? (data.harnessLabels[held.harness] ?? held.harness) : '';
		return {
			id: `role:${entry}`,
			who,
			name: `Herdr ${entry}`,
			where: `${file.path}: ${entry}`,
			value: held ? { harness: slot ? (held.harness ?? '') : fixed, model: held.model ?? '', thinking: held.thinking ?? '' } : null,
			text: held ? [label, held.model ?? 'no model'].filter(Boolean).join(': ') : 'unset',
			unit: held?.thinking ?? '',
			look: held ? 'value' : 'none',
			access
		};
	};
	const row = (id: string, label: string, description: string, part: Pick<Row, 'cells' | 'shared'>): Row => ({
		id: `role:${id}`,
		label,
		section: 'models',
		path: '',
		description,
		...part,
		differs: false,
		facts: [],
		explain: guide ? [guide] : [],
		raw: Object.fromEntries(
			[...entries.values()].filter((one) => one.entry === id || one.entry.startsWith(`${id}.`)).map((one) => [one.entry, one])
		)
	});
	const none = eachHarness(data, () => null);
	const pairs = [...entries.keys()].filter((entry) => !entry.startsWith('slot.')).map((entry) => {
		const dot = entry.lastIndexOf('.');
		return [entry.slice(0, dot), entry.slice(dot + 1)] as const;
	});
	const known = (harness: string) => data.harnesses.some(({ id }) => id === harness);
	const roles = [...new Set([...(choices?.herdrRoles ?? []), ...pairs.filter(([, one]) => known(one)).map(([role]) => role)])];
	const slots = [...new Set([...(choices?.herdrSlots ?? []), ...[...entries.keys()].filter((entry) => entry.startsWith('slot.')).map((entry) => entry.slice(5))])];
	return [
		...roles.map((role) => {
			const one = (harness: Harness) =>
				cell(`${role}.${harness}`, data.harnessLabels[harness], false, choices?.herdrRoles.includes(role) ?? false);
			return row(role, `role: ${role}`, 'The model of a new Herdr pane of this role. A pane reads the table at its start.', {
				cells: eachHarness(data, one),
				shared: null
			});
		}),
		...pairs.filter(([, harness]) => !known(harness)).map(([role, harness]) =>
			row(`${role}.${harness}`, `role: ${role} (${harness})`, '', { cells: none, shared: cell(`${role}.${harness}`, harness, false, false) })
		),
		...slots.map((slot) =>
			row(
				`slot.${slot}`,
				`reviewer slot ${slot}`,
				`Slot 1 wins over the reviewer cell of the same harness${'claude' in data.harnessLabels ? ' (and Claude account)' : ''}. Slots 2 to 4 are extra reviewers.`,
				{ cells: none, shared: cell(`slot.${slot}`, 'One harness', true, choices?.herdrSlots.includes(slot) ?? false) }
			)
		)
	];
}

// ---------------------------------------------------------------------------
// The modules of the catalog
// ---------------------------------------------------------------------------
type Module = ConfiguratrInventory['groups'][number]['items'][number];

function moduleAccess(data: ConfiguratrInventory): Access {
	return lock(data.edit ? LOCKS.module : LOCKS.local);
}

// The inventory has one state for the host, not one for each harness.
function moduleRow(data: ConfiguratrInventory, item: Module): Row {
	const plain = item.state === 'on' || item.state === 'off';
	return {
		id: `module:${item.name}`,
		label: item.name,
		section: 'modules',
		path: item.title,
		description: '',
		cells: eachHarness(data, () => null),
		shared: {
			id: `module:${item.name}`,
			who: 'This host',
			name: item.title,
			where: 'One state for the kit of this host.',
			value: item.state,
			text: plain ? item.state.toUpperCase() : item.state,
			unit: '',
			look: item.state === 'on' ? 'on' : item.state === 'off' ? 'off' : 'value',
			access: moduleAccess(data)
		},
		differs: false,
		facts: [
			['Installed', item.installed ?? 'no version'],
			['Pinned', item.pinned ?? 'no version']
		],
		explain: [item.explain],
		raw: item
	};
}

// ---------------------------------------------------------------------------
// The groups: the rows that differ between the harnesses first
// ---------------------------------------------------------------------------
export function matrixGroups(data: ConfiguratrInventory, waitingSkills: readonly string[] = []): Group[] {
	const settings = settingRows(data);
	const skills = data.skills.map((skill) => skillRow(data, skill, waitingSkills));
	const all = [...settings, ...skills];
	const differ = all.filter((row) => row.differs);
	const count = (rows: readonly Row[]) => {
		const locked = rows.filter(isReadOnly).length;
		return `${rows.length - locked} editable, ${locked} read-only`;
	};
	const group = (id: string, title: string, note: string, rows: Row[], sub = false): Group => ({ id, title, note, sub, rows });
	const roles = roleRows(data);
	const modules = data.groups.flatMap((one) => one.items);
	return [
		...(differ.length ? [group('differences', 'Differences', `${differ.length} rows`, differ)] : []),
		group('settings', 'Settings', count(settings), settings.filter((row) => !row.differs)),
		group('skills', 'Skills', count(skills), skills.filter((row) => !row.differs)),
		group('models', 'Herdr models', count(roles), roles),
		group('modules', 'Modules', `${modules.length} rows, read-only`, []),
		...data.groups.map((one) =>
			group(`group-${one.id ?? ''}`, one.title ?? '', '', one.items.map((item) => moduleRow(data, item)), true)
		)
	];
}

// ---------------------------------------------------------------------------
// One entry of a `levels` value, and the search of a cell
// ---------------------------------------------------------------------------
// The cell of the model `entry` of a `levels` cell: a choice of its own, which a save writes alone.
export function levelCell(cell: Cell, entry: string): Cell {
	const value = entriesOf(cell.value).find(([name]) => name === entry)?.[1] ?? null;
	const { access } = cell;
	return {
		...cell,
		id: `${cell.id}#${entry}`,
		name: `${entry} of ${cell.name}`,
		where: `${cell.where}.${entry}`,
		value,
		...shortValue('', value),
		access:
			access.kind === 'edit' && access.control.kind === 'levels' && access.write.to === 'entry'
				? { kind: 'edit', control: { kind: 'choice', options: access.control.options }, write: { ...access.write, entry } }
				: access
	};
}

// Apply the confirmed entry to the latest inventory. Another save may have finished in the meantime.
// Use the request value, not the input: numbers, trimmed text and Pi tool lists have a different form in the file.
export function withSavedEntry(data: ConfiguratrInventory, { file, key, entry, value }: ChangeBody): ConfiguratrInventory {
	if (file === 'herdr' && entry !== undefined) {
		const current = herdrEntries(data).filter((item) => item.entry !== entry);
		if (value !== null) {
			const role = value as Partial<RoleValue>;
			current.push({ entry, harness: role.harness ?? null, model: role.model ?? null, thinking: role.thinking ?? null });
		}
		return { ...data, modelsFile: { ...data.modelsFile, current } };
	}
	const settings = data.settings.map((block) => {
		if (block.harness !== file) return block;
		const held = block.keys.find((item) => item.key === key);
		let next = value;
		if (entry !== undefined) {
			const levels = Object.fromEntries(entriesOf(held?.value));
			if (value === null) delete levels[entry];
			else levels[entry] = value;
			next = levels;
		}
		const explain = held?.explain ?? block.controls?.find((item) => item.key === key)?.explain ?? '';
		return { ...block, keys: [...block.keys.filter((item) => item.key !== key), { key, value: next, explain }] };
	});
	return { ...data, settings };
}

// Only a levels cell has child IDs. A '#' in a skill path or a model name is literal.
export function matchesCell(cell: Cell, id: string | undefined): boolean {
	return id === cell.id || (cell.access.kind === 'edit' && cell.access.control.kind === 'levels' && !!id?.startsWith(`${cell.id}#`));
}

// The cell of a draft in the rows of a new inventory, or null when it is gone.
export function findCell(groups: readonly Group[], id: string): Cell | null {
	const cell = groups.flatMap((group) => group.rows.flatMap(cellsOf)).find((one) => matchesCell(one, id)) ?? null;
	return cell && cell.id !== id ? levelCell(cell, id.slice(cell.id.length + 1)) : cell;
}
