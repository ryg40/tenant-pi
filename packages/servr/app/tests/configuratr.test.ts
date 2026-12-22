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
	afterRead, checkDraft, dropDraft, editDraft, holdForRead, openDraft, putDraft, refreshDraft, reportSave, savedCell,
	saveDraft, withValue, type SaveNotices
} from '../src/lib/configuratr/drafts.ts';
import { markdownRenderer, type MarkdownRenderer } from '../src/lib/configuratr/markdown.ts';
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

	it('shows the message of a refusal because the file changed, keeps the form value and shows no Saved', async () => {
		const message = 'The file changed after the preview. Nothing changed; load the page again.';
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message } } }
		]);
		const view = await reviewChange(BODY, options);
		const pending = structuredClone(view.pending!);
		const saved = await confirmSave(view.pending!, options);
		expect(saved).toEqual({ ok: false, note: message });
		// The save that Save sends again is the same: the field keeps the value of the form.
		expect(view.pending).toEqual(pending);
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

	it('does not enable the Pi defaults when the last plain tool is unchecked', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } }
		]);
		const start = openDraft(findCell(matrixGroups(INVENTORY), 'setting:pi:defaultTools'))!;
		expect(start.value).toEqual(['read', 'grep']);
		const ready = await checkDraft(withValue(start, ['grep']), '', options);
		expect((await saveDraft(ready, options)).ok).toBe(true);
		// Pi reads ['+grep'] as the default tools plus grep, but ['grep'] as grep alone.
		expect(sent.at(-1)?.body).toMatchObject({ file: 'pi', key: 'defaultTools', value: ['grep'] });
	});

	it('uses the confirmed value as the baseline before the inventory reload', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } },
			{ status: 200, body: PREVIEW }
		]);
		const open = (data: ConfiguratrInventory) => openDraft(findCell(matrixGroups(data), 'setting:claude:theme'))!;
		const first = open(INVENTORY);
		const ready = await checkDraft(withValue(first, 'light'), '', options);
		const saved = await saveDraft(ready, options);
		if (!saved.ok || !saved.entry) throw new Error('Expected a confirmed setting');
		const again = open(withSavedEntry(INVENTORY, saved.entry));
		expect(again.start).toBe('light');
		const back = withValue(again, first.start);
		expect(back.phase).toBe('checking');
		await checkDraft(back, '', options);
		expect(sent.at(-1)?.body).toEqual({ ...BODY, value: 'dark' });
	});

	it('never marks a failed skill saved and keeps its failure when another cell saves', async () => {
		const { options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, error: null, failed: ['one'], notDone: [] } },
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, backup: 'backup' } }
		]);
		const groups = matrixGroups(INVENTORY);
		const skill = 'skill:skills/one:claude';
		const theme = 'setting:claude:theme';
		let notices: SaveNotices = { latest: null, failures: {} };
		async function save(id: string, value: string | boolean) {
			const draft = withValue(openDraft(findCell(groups, id))!, value);
			const result = await saveDraft(await checkDraft(draft, INVENTORY.skillsVersion!, options), options);
			if (!result.ok) throw new Error('Unexpected refusal');
			notices = reportSave(notices, id, result, true);
		}
		await save(skill, true);
		expect(savedCell(notices)).toBeNull();
		await save(theme, 'light');
		expect(savedCell(notices)?.id).toBe(theme);
		expect(notices.failures[skill]).toBeDefined();
	});

	it('cannot edit a cancelled conflict against the old value while Reload is pending', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message: 'changed' } } },
			{ status: 200, body: PREVIEW }
		]);
		const cell = findCell(matrixGroups(INVENTORY), 'setting:claude:theme')!;
		const ready = await checkDraft(withValue(openDraft(cell)!, 'light'), '', options);
		const refused = await saveDraft(ready, options);
		if (refused.ok) throw new Error('Expected a conflict');
		const held = new Set<string>();
		holdForRead(held, [refused.draft]);
		// Cancel removes the draft. The reopened cell still cannot take an edit.
		expect(editDraft(cell, 'dark', {}, held)).toBeNull();
		const fresh = findCell(matrixGroups(withSavedEntry(INVENTORY, BODY)), cell.id)!;
		held.clear();
		const again = editDraft(fresh, 'dark', {}, held);
		if (!again) throw new Error('The refreshed cell must accept edits');
		await checkDraft(again, '', options);
		expect(sent.at(-1)?.body).toEqual({ ...BODY, value: 'dark' });
	});

	it('keeps a lost save result unknown through a reverse edit and Cancel until a fresh read', async () => {
		const start = openDraft(findCell(matrixGroups(INVENTORY), 'setting:claude:theme'))!;
		for (const answer of [new TypeError('lost answer'), { status: 200, body: {} }, { status: 503, body: {} }]) {
			const { options } = fakeFetch([{ status: 200, body: PREVIEW }, answer]);
			const ready = await checkDraft(withValue(start, 'light'), '', options);
			const result = await saveDraft(ready, options);
			if (result.ok) throw new Error('The save has no confirmed result');
			expect(result.draft).toMatchObject({ value: 'light', phase: 'unknown', view: { refused: false, pending: null } });
			// Neither editor can reverse the change, even before a read has started.
			const held = new Set<string>();
			const { cell } = start;
			const pending = putDraft({}, result.draft);
			expect(editDraft(cell, start.value, pending, held)).toBeNull();
			expect(pending[cell.id].unknown).toBeDefined();
			const cancelled = dropDraft(pending, cell.id);
			expect(cancelled[cell.id].draft).toBeUndefined();
			expect(cancelled[cell.id].unknown).toBeDefined();
			expect(editDraft(cell, start.value, cancelled, held)).toBeNull();

			const data = withSavedEntry(INVENTORY, BODY);
			expect(afterRead(cancelled, {}, data)[cell.id].unknown).toBeDefined();
			const fresh = afterRead(cancelled, pending, data);
			expect(fresh[cell.id]).toBeUndefined();
			const groups = matrixGroups(data);
			expect(editDraft(findCell(groups, cell.id)!, start.value, fresh, held)?.phase).toBe('checking');
			expect(refreshDraft(result.draft, groups)?.phase).toBe('idle');
		}
	});

	it('keeps the draft across a reload when the skill path contains #', async () => {
		const skill = { ...INVENTORY.skills[0], path: 'skills/a#b/k' };
		const data = { ...INVENTORY, skills: [skill] };
		const row = matrixGroups(data).flatMap((group) => group.rows).find((one) => one.path === skill.path)!;
		const draft = withValue(openDraft(row.cells.claude)!, true);
		const moved = refreshDraft(draft, matrixGroups(data));
		expect(moved).toMatchObject({ value: true, phase: 'checking' });
		const { sent, options } = fakeFetch([{ status: 200, body: PREVIEW }]);
		await checkDraft(moved!, data.skillsVersion!, options);
		expect(sent[0].body).toMatchObject({ changes: [{ skill: skill.path, harness: 'claude', on: true }] });
	});

	it('keeps the draft of the owner after a refused save', async () => {
		const message = 'The file changed after the preview. Nothing changed; load the page again.';
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message } } },
			{ status: 200, body: { ...PREVIEW, version: 'w'.repeat(64) } }
		]);
		const start = openDraft(findCell(matrixGroups(INVENTORY), 'setting:claude:theme'))!;
		const ready = await checkDraft(withValue(start, 'light'), '', options);
		const refused = await saveDraft(ready, options);
		expect(refused.ok).toBe(false);
		if (refused.ok) return;
		expect(refused.draft).toMatchObject({ value: 'light', phase: 'refused', view: { note: message, pending: null } });
		// The next preview sends the same value, and only then a save is possible again.
		const again = await checkDraft(refused.draft, '', options);
		expect(sent[2].body).toEqual(BODY);
		expect(again.view?.pending).toEqual({ action: 'save', body: { ...BODY, version: 'w'.repeat(64) } });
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
