// The Artifactr app page: the row actions, one-page refresh and the links of the shell.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArtifactrItem, ArtifactrPage } from '../src/lib/client/artifactr.ts';
import {
	CONFIRM_MIN_MS, createActions, fromFragment, retryable, toFragment, type ActionState
} from '../src/lib/artifactr/list.ts';
import { createLiveList } from '../src/lib/artifactr/live.ts';
import { createBandReader, decodeBandCounts, newSlugs, sectionLinks, type BandCounts } from '../src/lib/client/shell.ts';

const item = (slug: string, over: Partial<ArtifactrItem> = {}): ArtifactrItem => ({
	slug,
	title: `Title ${slug}`,
	file: `${slug}.html`,
	repo: 'repo-a',
	type: 'HTML',
	created: '2026-12-01T10:00:00Z',
	updated: null,
	version: '2026-12-01T10:00:00Z',
	moveId: '',
	size: 100,
	archived: false,
	thumbnail: null,
	...over
});

const page = (items: ArtifactrItem[], state = 'state-1'): ArtifactrPage => ({
	state,
	retention: 'Retention: none',
	counts: { live: items.filter((i) => !i.archived).length, archived: items.filter((i) => i.archived).length },
	items,
	total: items.length, page: 1, pages: 1, repos: [],
	next: null
});

describe('selected actions', () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

	it('never archives or deletes a replacement after a checked row refreshes', async () => {
		const write = vi.fn(async () => ({ ok: true as const, value: { slug: 'a', moveId: 'moved' } }));
		for (const action of ['archive', 'delete'] as const) {
			const actions = createActions(write);
			const checked = item('a', { archived: action === 'delete' });
			actions.check([checked], true);
			actions.refresh([{ ...checked, version: 'replacement' }], true);
			await actions.start(action);
			vi.advanceTimersByTime(CONFIRM_MIN_MS);
			await actions.confirm();
		}
		expect(write).not.toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ version: 'replacement' }));
	});

	it('ignores a second activation when a fast reply puts another item under the control', async () => {
		const sent: string[] = [];
		const actions = createActions(async (_, row) => {
			sent.push(row.slug);
			return { ok: true, value: { slug: row.slug, moveId: 'moved' } };
		});
		await actions.single('archive', item('first'));
		vi.advanceTimersByTime(245);
		await actions.single('archive', item('second'));
		expect(sent).toEqual(['first']);
	});

	it('reports a sent batch after Clear without reselecting failures or including an arrival', async () => {
		const state: ActionState = { checked: new Map() };
		const sent: string[] = [];
		const actions = createActions(async (_, row) => {
			sent.push(row.slug);
			return row.slug === 'b'
				? { ok: false, error: { kind: 'network', message: '' } }
				: { ok: true, value: { slug: row.slug, moveId: 'receipt' } };
		}, state);
		actions.check([item('a'), item('b')], true);
		const task = actions.start('archive');
		actions.clear();
		actions.refresh([item('arrival')], true);
		await task;
		expect(sent.sort()).toEqual(['a', 'b']);
		expect(state.result?.success).toMatchObject([{ slug: 'a', moveId: 'receipt' }]);
		expect(state.result?.failed).toMatchObject([{ item: { slug: 'b' }, code: 'UNKNOWN' }]);
		expect([...state.checked.keys()]).toEqual([]);
	});

	describe('delete confirmation', () => {
		const saved = item('a', { archived: true });
		const setup = () => {
			const write = vi.fn(async () => ({ ok: true as const, value: { slug: 'a' } }));
			return { write, actions: createActions(write) };
		};

		it('refuses a live item', async () => {
			const { write, actions } = setup();
			actions.start('delete', [item('a')]);
			vi.advanceTimersByTime(CONFIRM_MIN_MS);
			await actions.confirm();
			expect(write).not.toHaveBeenCalled();
		});

		it('refuses a confirmation after Cancel', async () => {
			const { write, actions } = setup();
			actions.start('delete', [saved]);
			actions.cancel();
			vi.advanceTimersByTime(CONFIRM_MIN_MS);
			await actions.confirm();
			expect(write).not.toHaveBeenCalled();
		});

		for (const [name, changed] of [
			['live', item('a')],
			['of another version', { ...saved, version: 'new' }],
			['of another move', { ...saved, moveId: 'new' }],
			['gone', item('other')]
		] as const) {
			it(`refuses an item that is ${name} after a refresh`, async () => {
				const { write, actions } = setup();
				actions.start('delete', [saved]);
				vi.advanceTimersByTime(CONFIRM_MIN_MS);
				actions.refresh([changed], true);
				await actions.confirm();
				expect(write).not.toHaveBeenCalled();
			});
		}

		it('refuses a premature confirmation, also after an earlier delete was armed, and deletes one time', async () => {
			const { write, actions } = setup();
			actions.start('delete', [saved]);
			vi.advanceTimersByTime(CONFIRM_MIN_MS);
			actions.cancel();
			actions.start('delete', [saved]);
			vi.advanceTimersByTime(CONFIRM_MIN_MS - 1);
			await actions.confirm();
			expect(write).not.toHaveBeenCalled();
			vi.advanceTimersByTime(1);
			await actions.confirm();
			await actions.confirm();
			expect(write.mock.calls).toEqual([['delete', saved]]);
		});
	});

	it('does not resend a checked action on a fast second tap after a lost reply', async () => {
		const sent: string[] = [];
		const actions = createActions(async (action, row) => {
			sent.push(action + ':' + row.slug);
			return { ok: false, error: { kind: 'network', message: '' } };
		});
		actions.check([item('a')], true);
		const result = await actions.start('archive');
		vi.advanceTimersByTime(190);
		await actions.start('archive');
		expect(sent).toEqual(['archive:a']);
		expect(result?.success).toEqual([]);
		expect(result?.failed[0].code).toBe('UNKNOWN');
	});

	it('keeps the refusal of an interrupted replacement and offers a retry only for the other failures', async () => {
		// The code that the server sends for an interrupted replacement (servr_server.py).
		const actions = createActions(async (_, row) => ({
			ok: false,
			error: row.slug === 'a'
				? { kind: 'status', status: 409, code: 'REPLACE_INTERRUPTED', message: '' }
				: { kind: 'network', message: '' }
		}));
		actions.check([item('a'), item('b')], true);
		const result = await actions.start('archive');
		const codes = Object.fromEntries(result!.failed.map(({ item, code }) => [item.slug, code]));
		expect(codes).toEqual({ a: 'REPLACE_INTERRUPTED', b: 'UNKNOWN' });
		expect(retryable(result!).map(({ item }) => item.slug)).toEqual(['b']);
	});
});

describe('page refresh', () => {
	it('replaces the visible page on a change without fetching the next page', async () => {
		const asked: string[] = [];
		const query = () => toFragment(fromFragment('#view=gallery&repo=repo-a&filter=Title&new=1&page=2'));
		const main = createLiveList('live', page([item('a')]), () => {}, undefined, query, {
			getState: async () => ({ ok: true, value: { state: 'state-9', count: 30 } }),
			listItems: async (_list, options) => {
				asked.push(options);
				return { ok: true, value: { ...page([item('x')], 'state-9'), page: 2, pages: 3, next: 'more' } };
			}
		});
		await main.poll();
		expect(main.snapshot.items.map((i) => i.slug)).toEqual(['x']);
		for (const options of asked) {
			expect(Object.fromEntries(new URLSearchParams(options))).toEqual({
				view: 'gallery', sort: 'created', repo: 'repo-a', filter: 'Title', new: '1', page: '2'
			});
		}
	});

	// The band read of the layout with a fake read: `unseen` is the answer of the server. Each read copies it, as a real
	// answer does, so only a new read shows a change of `unseen`.
	const fakeBand = (unseen: string[]) => {
		let counts: BandCounts | null = null;
		const reader = createBandReader(
			(next) => (counts = next),
			async () => ({
				ok: true,
				value: decodeBandCounts({ counts: { artifactr: { count: unseen.length, label: 'x', slugs: [...unseen] } } })
			})
		);
		return { reader, unseen, fresh: () => newSlugs(counts) };
	};
	// The fake reads answer at once: one turn of the event loop runs each read that a change asked.
	const settle = () => new Promise((done) => setTimeout(done, 0));

	it('shows a restored unopened row: the change of the rows asks the band read that names it', async () => {
		const band = fakeBand(['a']);
		await band.reader.refresh();
		const main = createLiveList('live', page([item('a'), item('b')]), () => {}, band.reader, () => '', {
			getState: async () => ({ ok: true, value: { state: 'state-2', count: 3 } }),
			listItems: async () => ({ ok: true, value: page([item('r'), item('a'), item('b')], 'state-2') })
		});
		const newOnly = () => main.snapshot.items.filter((i) => band.fresh()?.has(i.slug)).map((i) => i.slug).sort();
		expect(newOnly()).toEqual(['a']);
		// Restored in another window: back on the main list and not opened.
		band.unseen.push('r');
		await main.poll();
		await settle();
		expect(newOnly()).toEqual(['a', 'r']);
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
