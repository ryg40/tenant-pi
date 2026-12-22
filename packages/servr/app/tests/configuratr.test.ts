// The Configuratr app page: the review and save flow with a fake fetch, and the Markdown of an explanation with the
// renderer files of the server.
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
	confirmSave,
	reviewChange,
	type ChangeBody,
	type ConfiguratrInventory
} from '../src/lib/client/configuratr.ts';
import {
	cancelDraft, editCell, finishRead, finishSave, openDraft, phaseOf, previewDraft, previewed, sendDraft, shownGroups,
	startRead, startSave, type CellRecords, type DraftValue, type SaveResult
} from '../src/lib/configuratr/drafts.ts';
import { markdownRenderer, type MarkdownRenderer } from '../src/lib/configuratr/markdown.ts';
import type { RequestOptions } from '../src/lib/client/http.ts';
import { cellsOf, findCell, matrixGroups, withSavedEntry } from '../src/lib/configuratr/matrix.ts';

type Sent = { url: string; body: unknown };

// A fake fetch: each call takes the next answer and records the URL and the JSON body of the request.
function fakeFetch(answers: Array<{ status: number; body: unknown } | Error>) {
	const sent: Sent[] = [];
	const fetchImpl: typeof fetch = async (input, init) => {
		sent.push({ url: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined });
		const next = answers.shift();
		if (!next) throw new Error('no answer left');
		if (next instanceof Error) throw next;
		return new Response(JSON.stringify(next.body), {
			status: next.status,
			headers: { 'content-type': 'application/json' }
		});
	};
	return { sent, options: { fetchImpl, delays: [] } };
}

const BODY: ChangeBody = { file: 'claude', key: 'theme', value: 'light' };
const PREVIEW = {
	file: 'claude',
	path: '~/.claude/settings.json',
	changed: true,
	diff: [
		['-', 'theme: "dark"'],
		['+', 'theme: "light"']
	],
	version: 'v'.repeat(64)
};

describe('Configuratr review and save', () => {
	it('sends the version token of the preview unchanged with the body of the form to the save', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, version: undefined, backup: '~/.claude/settings.json.bak-1' } }
		]);
		const view = await reviewChange(BODY, options);
		expect(view.pending).toEqual({ action: 'save', body: { ...BODY, version: PREVIEW.version } });
		const saved = await confirmSave(view.pending!, options);
		expect(sent.map((one) => one.url)).toEqual(['/api/configuratr/preview', '/api/configuratr/save']);
		expect(sent[0].body).toEqual(BODY);
		expect(sent[1].body).toEqual({ ...BODY, version: PREVIEW.version });
		expect(saved.ok).toBe(true);
		if (saved.ok) expect(saved.view.pending).toBeNull();
	});

	it('shows the message of a refusal because the file changed, and no Saved', async () => {
		const message = 'The file changed after the preview. Nothing changed; load the page again.';
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message } } }
		]);
		const view = await reviewChange(BODY, options);
		const saved = await confirmSave(view.pending!, options);
		expect(saved).toEqual({ ok: false, note: message });
		expect(sent).toHaveLength(2);
	});

	it('shows no Saved after a save that failed on the way', async () => {
		const { sent, options } = fakeFetch([{ status: 200, body: PREVIEW }, new TypeError('network down')]);
		const view = await reviewChange(BODY, options);
		const saved = await confirmSave(view.pending!, options);
		expect(saved.ok).toBe(false);
		if (!saved.ok) expect(saved.note).not.toMatch(/^Saved/);
		// One request for the save: a write runs once, with no retry.
		expect(sent).toHaveLength(2);
	});

	it('offers no save when the value is already in the file', async () => {
		const { options } = fakeFetch([{ status: 200, body: { ...PREVIEW, changed: false, diff: [] } }]);
		const view = await reviewChange(BODY, options);
		expect(view.pending).toBeNull();
	});
});

// An inventory of the local address with one cell of each kind of lock beside cells that the server can write.
const INVENTORY: ConfiguratrInventory = {
	edit: true,
	host: 'host',
	time: 'now',
	note: '',
	catalog: 'ok',
	inventoryError: null,
	hosts: [],
	harnessLabels: { pi: 'Pi', claude: 'Claude Code', agy: 'agy' },
	harnesses: [
		{ id: 'pi', short: 'Pi', levels: ['low', 'high'], lowest: null },
		{ id: 'claude', short: 'CC', levels: ['low', 'high'], lowest: 'low' },
		{ id: 'agy', short: 'agy', levels: ['low', 'high'], lowest: null }
	],
	groups: [
		{
			id: 'core',
			title: 'Core',
			items: [{ name: 'mod', title: 'Mod', state: 'on', kind: 'on', installed: null, pinned: null, explain: 'x-mod' }]
		}
	],
	settings: [
		{
			harness: 'pi',
			label: 'Pi',
			path: '~/pi.json',
			state: 'ok',
			keys: [
				{ key: 'packages', value: ['one'], explain: 'x-core' },
				{ key: 'defaultTools', value: ['read', '+grep'], explain: 'x-core' }
			],
			controls: [
				{ key: 'defaultTools', explain: 'x-core', kind: 'list' },
				{ key: 'theme', explain: 'x-core', kind: 'choice', choices: ['dark', 'light'] },
				{ key: 'packages', explain: 'x-core', kind: 'read-only' }
			]
		},
		{
			harness: 'claude',
			label: 'Claude Code',
			path: '~/.claude/settings.json',
			state: 'ok',
			keys: [{ key: 'theme', value: 'dark', explain: 'x-claude-code' }],
			controls: [{ key: 'theme', explain: 'x-claude-code', kind: 'choice', choices: ['dark', 'light'] }]
		},
		{ harness: 'agy', label: 'agy', path: '~/agy.json', state: 'missing', keys: [], controls: [{ key: 'model', explain: 'x-agy', kind: 'text' }] }
	],
	skills: [
		{
			name: 'one',
			description: '',
			path: 'skills/one',
			explain: 'x-other-skills',
			links: { claude: false, pi: true, agy: false },
			locks: { claude: null, pi: 'A package entry loads it.' }
		}
	],
	models: [],
	modelsFile: { path: '~/models.json', state: 'missing', current: [] },
	explanations: [],
	choices: { levels: ['low', 'high'], herdrRoles: ['worker'], herdrHarnesses: ['pi', 'claude', 'agy'], herdrSlots: ['1'] },
	skillsVersion: 's'.repeat(64)
};

// The operations of the page on the records of the cells, with the reads and the notices left out.
function editor(options: RequestOptions, data = INVENTORY) {
	let records: CellRecords = {};
	const page = {
		cell: (id: string) => findCell(shownGroups(data, records), id)!,
		record: (id: string) => records[id],
		phase: (id: string) => phaseOf(records[id]),
		// False: the cell takes no edit.
		edit(id: string, value: DraftValue): boolean {
			const next = editCell(records, page.cell(id), value);
			records = next ?? records;
			return next !== null;
		},
		async preview(id: string) {
			const draft = records[id].draft!;
			records = previewed(records, draft, await previewDraft(draft, data.skillsVersion ?? '', options));
		},
		// null: there is no preview to save, so no request goes out.
		async save(id: string): Promise<SaveResult | null> {
			const next = startSave(records, id);
			if (!next) return null;
			records = next;
			const result = await sendDraft(records[id].draft!, options);
			records = finishSave(records, id, result);
			return result;
		},
		cancel(id: string) {
			records = cancelDraft(records, id);
		},
		// The start of a read; the answer of it is the second call.
		read() {
			const atStart = (records = startRead(records));
			return (answer: ConfiguratrInventory) => {
				const done = finishRead(records, atStart, answer);
				data = answer;
				records = done.records;
				return done;
			};
		}
	};
	return page;
}

const THEME = 'setting:claude:theme';
const SKILL = 'skill:skills/one:claude';
const CONFLICT = 'The file changed after the preview. Nothing changed; load the page again.';

describe('Configuratr matrix', () => {
	it('offers no save in a locked or read-only row', () => {
		const groups = matrixGroups(INVENTORY);
		const draft = (id: string) => {
			const cell = findCell(groups, id);
			expect(cell, id).not.toBeNull();
			return openDraft(cell);
		};
		// A key that loads code, a missing file, a locked skill, a skill cell with no state, a module, a missing role table.
		for (const id of ['setting:pi:packages', 'setting:agy:model', 'skill:skills/one:pi', 'skill:skills/one:agy', 'module:mod', 'role:worker.pi']) {
			expect(draft(id), id).toBeNull();
		}
		// The cells beside them can save, so the check above is not empty.
		expect(draft('setting:claude:theme')).not.toBeNull();
		expect(draft('skill:skills/one:claude')).not.toBeNull();
		// The public address: no cell can save, also when the answer holds the facts of the edit controls.
		const cells = matrixGroups({ ...INVENTORY, edit: false }).flatMap((group) => group.rows.flatMap(cellsOf));
		expect(cells.length).toBeGreaterThan(0);
		expect(cells.filter((cell) => openDraft(cell) !== null)).toEqual([]);
	});

	it('makes one column and no row of another harness for an edition with only Pi', () => {
		// Defect: the core edition draws a column, a row of n/a cells or a control of a harness that it leaves out.
		const core: ConfiguratrInventory = {
			...INVENTORY,
			harnessLabels: { pi: 'Pi' },
			harnesses: INVENTORY.harnesses.filter(({ id }) => id === 'pi'),
			settings: INVENTORY.settings.filter((file) => file.harness === 'pi'),
			skills: INVENTORY.skills.map((skill) => ({ ...skill, links: { pi: skill.links.pi }, locks: { pi: skill.locks?.pi ?? null } })),
			modelsFile: { path: '~/models.json', state: 'ok', current: [{ entry: 'worker.pi', harness: null, model: 'm', thinking: null }] },
			choices: { ...INVENTORY.choices!, herdrHarnesses: ['pi'] }
		};
		const rows = matrixGroups(core).flatMap((group) => group.rows);
		expect(rows.length).toBeGreaterThan(0);
		expect(rows.filter((row) => !row.shared && Object.keys(row.cells).join() !== 'pi').map((row) => row.id)).toEqual([]);
		expect(rows.filter((row) => !row.shared && row.cells.pi === null).map((row) => row.id)).toEqual([]);
		// The Pi cells still save, so the checks above are not empty.
		for (const id of ['setting:pi:theme', 'role:worker.pi']) expect(openDraft(findCell(matrixGroups(core), id)), id).not.toBeNull();
	});

	it('writes a Pi tool list that keeps the unchecked tools off', async () => {
		// Pi reads a list with modifiers only, such as ['+grep'], as the default tools plus grep. ['grep'] is grep alone.
		const cases: [held: string[] | null, on: string[], sent: string[]][] = [
			[['read', '+grep'], ['grep'], ['grep']],
			[['read', '+grep'], [], ['-read', '-bash', '-edit', '-write']],
			[null, [], ['-read', '-bash', '-edit', '-write']],
			[['+grep', '-bash'], ['read', 'grep'], ['+grep', '-bash', '-edit', '-write']],
			[['+grep', '-bash'], [], ['-bash', '-read', '-edit', '-write']],
			[['read', '+ext'], ['ext'], ['+ext', '-read', '-bash', '-edit', '-write']],
			[['read', '+ext'], [], ['-read', '-bash', '-edit', '-write']],
			[['-ext'], ['read'], ['-ext', '-bash', '-edit', '-write']]
		];
		for (const [held, on, want] of cases) {
			const settings = INVENTORY.settings.map((file) =>
				file.harness === 'pi' ? { ...file, keys: held ? [{ key: 'defaultTools', value: held, explain: 'x-core' }] : [] } : file
			);
			const { sent, options } = fakeFetch([{ status: 200, body: PREVIEW }]);
			const page = editor(options, { ...INVENTORY, settings });
			const id = 'setting:pi:defaultTools';
			page.edit(id, on);
			await page.preview(id);
			// The order of modifiers of different tools has no meaning.
			expect((sent[0].body as { value: string[] }).value.toSorted(), `${JSON.stringify(held)} to ${JSON.stringify(on)}`).toEqual(want.toSorted());
		}
	});

	it('uses the confirmed value as the baseline before the inventory reload', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } },
			{ status: 200, body: PREVIEW }
		]);
		const page = editor(options);
		page.edit(THEME, 'light');
		await page.preview(THEME);
		expect((await page.save(THEME))?.ok).toBe(true);
		expect(openDraft(page.cell(THEME))?.start).toBe('light');
		page.edit(THEME, 'dark');
		await page.preview(THEME);
		expect(sent.at(-1)?.body).toEqual({ ...BODY, value: 'dark' });
	});

	it('never marks a partial skill save as saved, and keeps its failure through a read and the save of another cell', async () => {
		const { options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, error: null, failed: ['one'], notDone: [] } },
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } }
		]);
		const page = editor(options);
		page.edit(SKILL, true);
		await page.preview(SKILL);
		expect(await page.save(SKILL)).toMatchObject({ ok: true, kind: 'partial' });
		// Only a read can tell the state of the skill.
		expect(page.edit(SKILL, false)).toBe(false);
		page.read()(INVENTORY);
		page.edit(THEME, 'light');
		await page.preview(THEME);
		expect(await page.save(THEME)).toMatchObject({ ok: true, kind: 'saved' });
		expect(page.record(SKILL).failure?.kind).toBe('partial');
		expect(page.edit(SKILL, true)).toBe(true);
	});

	it('shows an open partial skill save again after a later refusal and a read', async () => {
		const { options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, error: null, failed: ['one'], notDone: [] } },
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message: CONFLICT } } }
		]);
		const page = editor(options);
		for (const kind of ['partial', 'refused']) {
			page.edit(SKILL, true);
			await page.preview(SKILL);
			expect(await page.save(SKILL)).toMatchObject({ kind });
			page.read()(INVENTORY);
		}
		expect(page.record(SKILL).failure?.kind).toBe('partial');
	});

	it('cannot edit a cancelled conflict against the old value before a read that starts after it', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message: CONFLICT } } },
			{ status: 200, body: PREVIEW }
		]);
		const page = editor(options);
		page.edit(THEME, 'light');
		await page.preview(THEME);
		const early = page.read();
		await page.save(THEME);
		page.cancel(THEME);
		expect(page.record(THEME).draft).toBeNull();
		expect(page.edit(THEME, 'dark')).toBe(false);
		// The answer of a read from before the conflict can hold the old file.
		early(INVENTORY);
		expect(page.edit(THEME, 'dark')).toBe(false);
		const late = page.read();
		expect(page.edit(THEME, 'dark')).toBe(false);
		late(withSavedEntry(INVENTORY, BODY));
		expect(page.edit(THEME, 'dark')).toBe(true);
		await page.preview(THEME);
		expect(sent.at(-1)?.body).toEqual({ ...BODY, value: 'dark' });
	});

	it('keeps a lost save result unknown through a reverse edit and Cancel until a fresh read', async () => {
		for (const answer of [new TypeError('lost answer'), { status: 200, body: {} }, { status: 503, body: {} }]) {
			const { options } = fakeFetch([{ status: 200, body: PREVIEW }, answer]);
			const page = editor(options);
			page.edit(THEME, 'light');
			await page.preview(THEME);
			const early = page.read();
			expect((await page.save(THEME))?.ok).toBe(false);
			// Neither editor can reverse the change, even before a read has started.
			expect(page.edit(THEME, 'dark')).toBe(false);
			const data = withSavedEntry(INVENTORY, BODY);
			early(data);
			expect(page.phase(THEME)).toBe('unknown');
			expect(page.record(THEME).draft?.value).toBe('light');
			page.cancel(THEME);
			expect(page.phase(THEME)).toBe('unknown');
			expect(page.edit(THEME, 'dark')).toBe(false);
			page.read()(data);
			expect(page.edit(THEME, 'dark')).toBe(true);
		}
	});

	it('keeps the draft across a reload when the skill path contains #', async () => {
		const skill = { ...INVENTORY.skills[0], path: 'skills/a#b/k' };
		const data = { ...INVENTORY, skills: [skill] };
		const { sent, options } = fakeFetch([{ status: 200, body: PREVIEW }]);
		const page = editor(options, data);
		const id = `skill:${skill.path}:claude`;
		page.edit(id, true);
		page.read()(data);
		await page.preview(id);
		expect(sent[0].body).toMatchObject({ changes: [{ skill: skill.path, harness: 'claude', on: true }] });
	});

	it('keeps the draft of the owner after a refused save, and saves it only after a new preview', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message: CONFLICT } } },
			{ status: 200, body: { ...PREVIEW, version: 'w'.repeat(64) } },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } }
		]);
		const page = editor(options);
		page.edit(THEME, 'light');
		await page.preview(THEME);
		expect(await page.save(THEME)).toMatchObject({ ok: false, kind: 'refused', note: CONFLICT });
		expect(page.record(THEME).draft?.value).toBe('light');
		expect(await page.save(THEME)).toBeNull();
		page.read()(INVENTORY);
		expect(page.record(THEME).draft?.value).toBe('light');
		expect(await page.save(THEME)).toBeNull();
		expect(sent).toHaveLength(2);
		await page.preview(THEME);
		expect(sent[2].body).toEqual(BODY);
		await page.save(THEME);
		expect(sent[3].body).toEqual({ ...BODY, version: 'w'.repeat(64) });
	});
});

describe('Configuratr explanation Markdown', () => {
	// The renderer files of the server, as the page loads them from /static/.
	const web = fileURLToPath(new URL('../../server/web/', import.meta.url));
	const load = async () => ({
		render: ((await import(pathToFileURL(`${web}chat-markdown.js`).href)) as { markdownHtml: MarkdownRenderer }).markdownHtml,
		marked: createRequire(web)('./vendor/marked.umd.js') as unknown
	});

	it('escapes a raw script element and an image with an onerror handler', async () => {
		const render = markdownRenderer(load);
		const html = await render(
			'Text\n\n<script>globalThis.hit = 1</script>\n\nInline <img src="x" onerror="globalThis.hit = 2"> end\n\n' +
				'[bad](javascript:globalThis.hit=3) and ![pic](x)'
		);
		expect(html).not.toBeNull();
		expect(html).not.toMatch(/<script|<img|href="javascript/i);
		expect(html).toContain('&lt;script&gt;');
		expect(html).toContain('&lt;img');
	});

	it('loads the renderer once and again after a failed load', async () => {
		let calls = 0;
		const render = markdownRenderer(async () => {
			calls += 1;
			if (calls === 1) throw new Error('not loaded');
			return load();
		});
		await expect(render('a')).rejects.toThrow('not loaded');
		await render('b');
		await render('c');
		expect(calls).toBe(2);
	});
});
