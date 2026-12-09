// The Artifactr app page: the row actions, the merge of a changes answer and the links of the shell.
import { describe, expect, it } from 'vitest';
import type { ArtifactrChanges, ArtifactrItem, ArtifactrPage } from '../src/lib/client/artifactr.ts';
import { createRowActions, mergeChanges } from '../src/lib/artifactr/list.ts';
import { createLiveList, pressRow } from '../src/lib/artifactr/live.ts';
import { sectionLinks } from '../src/lib/client/shell.ts';

const item = (slug: string, over: Partial<ArtifactrItem> = {}): ArtifactrItem => ({
	slug,
	title: `Title ${slug}`,
	file: `${slug}.html`,
	repo: 'repo-a',
	type: 'HTML',
	created: '2026-12-01T10:00:00Z',
	updated: null,
	version: '2026-12-01T10:00:00Z',
	size: 100,
	archived: false,
	...over
});

const changes = (over: Partial<ArtifactrChanges>): ArtifactrChanges => ({
	state: 'state-2',
	reset: false,
	retention: 'Retention: none',
	changed: [],
	removed: [],
	counts: { live: 2, archived: 0 },
	...over
});

const page = (items: ArtifactrItem[], state = 'state-1'): ArtifactrPage => ({
	state,
	retention: 'Retention: none',
	counts: { live: items.filter((i) => !i.archived).length, archived: items.filter((i) => i.archived).length },
	items,
	next: null
});

describe('row actions', () => {
	it('sends a delete only for an archived item and only after the confirm click', async () => {
		const sent: string[] = [];
		const actions = createRowActions({
			write: async (action, slug) => {
				sent.push(`${action} ${slug}`);
				return { ok: true, value: { slug } };
			}
		});
		expect((await actions.press(item('live-1'), 'delete')).kind).toBe('refused');
		const archived = item('old-1', { archived: true });
		expect((await actions.press(archived, 'delete')).kind).toBe('armed');
		expect(sent).toEqual([]);
		expect((await actions.press(archived, 'delete')).kind).toBe('done');
		expect(sent).toEqual(['delete old-1']);
		actions.disarm();
	});

	it('keeps the row when the delete answers 409 NOT_ARCHIVED or the archive fails', async () => {
		const actions = createRowActions({
			write: async (action) => ({
				ok: false,
				error:
					action === 'delete'
						? { kind: 'status', status: 409, code: 'NOT_ARCHIVED', message: 'not archived' }
						: { kind: 'status', status: 500, code: 'STORE_ERROR', message: 'store error' }
			})
		});
		const archived = item('old-1', { archived: true });
		const archive = createLiveList('archived', page([archived]), () => {});
		await pressRow(actions, archive, archived, 'delete');
		const error = await pressRow(actions, archive, archived, 'delete');
		expect(error?.code).toBe('NOT_ARCHIVED');
		expect(archive.snapshot.items.map((i) => i.slug)).toEqual(['old-1']);

		const main = createLiveList('live', page([item('live-1')]), () => {});
		const failed = await pressRow(actions, main, item('live-1'), 'archive');
		expect(failed?.code).toBe('STORE_ERROR');
		expect(main.snapshot.items.map((i) => i.slug)).toEqual(['live-1']);
	});
});

describe('merge of a changes answer', () => {
	it('drops a removed slug, replaces a changed version and drops an item that moved to the archive', () => {
		const items = [item('a'), item('b'), item('c')];
		const merged = mergeChanges(
			items,
			changes({
				changed: [item('b', { version: 'v2', title: 'New title' }), item('c', { archived: true }), item('d')],
				removed: ['a']
			}),
			'live'
		);
		expect(merged?.map((i) => [i.slug, i.version])).toEqual([
			['d', '2026-12-01T10:00:00Z'],
			['b', 'v2']
		]);
	});

	it('reads the list again after a reset answer', async () => {
		const asked: (string | null)[] = [];
		const fresh = page([item('x')], 'state-9');
		const main = createLiveList('live', page([item('a')]), () => {}, {
			getState: async () => ({ ok: true, value: { state: 'state-9', count: 1 } }),
			getChanges: async () => ({ ok: true, value: changes({ reset: true }) }),
			listItems: async (_list, cursor) => {
				asked.push(cursor);
				return { ok: true, value: fresh };
			}
		});
		await main.poll();
		expect(asked).toEqual([null]);
		expect(main.snapshot.items.map((i) => i.slug)).toEqual(['x']);
	});
});

describe('section links of the shell', () => {
	it('makes a full-load link for each section that appPages does not name', () => {
		const links = sectionLinks(['travelr'], '/travelr');
		expect(links.find((link) => link.id === 'travelr')?.soft).toBe(true);
		expect(links.find((link) => link.id === 'artifactr')?.soft).toBe(false);
		expect(sectionLinks(null, '/artifactr').every((link) => !link.soft)).toBe(true);
		const app = sectionLinks(['artifactr'], '/artifactr/archive').find((link) => link.id === 'artifactr');
		expect(app).toMatchObject({ soft: true, current: true });
	});
});
