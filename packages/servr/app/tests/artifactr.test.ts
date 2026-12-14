// The Artifactr app page: the row actions, one-page refresh and the links of the shell.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArtifactrItem, ArtifactrPage } from '../src/lib/client/artifactr.ts';
import { CONFIRM_MIN_MS, createRowActions, fromFragment, toFragment } from '../src/lib/artifactr/list.ts';
import { createLiveList, pressRow } from '../src/lib/artifactr/live.ts';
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

describe('row actions', () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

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
		vi.advanceTimersByTime(CONFIRM_MIN_MS);
		expect((await actions.press(archived, 'delete')).kind).toBe('done');
		expect(sent).toEqual(['delete old-1']);
		actions.disarm();
	});

	it('writes nothing for a confirm that comes too soon after the arm, and keeps the arm', async () => {
		const sent: string[] = [];
		const actions = createRowActions({
			write: async (action, slug) => {
				sent.push(`${action} ${slug}`);
				return { ok: true, value: { slug } };
			}
		});
		const archived = item('old-1', { archived: true });
		expect((await actions.press(archived, 'delete')).kind).toBe('armed');
		vi.advanceTimersByTime(50);
		expect((await actions.press(archived, 'delete')).kind).not.toBe('done');
		expect(sent).toEqual([]);
		// A new arm after a disarm waits CONFIRM_MIN_MS again, also when the window of the last arm has passed.
		vi.advanceTimersByTime(CONFIRM_MIN_MS);
		actions.disarm();
		expect((await actions.press(archived, 'delete')).kind).toBe('armed');
		vi.advanceTimersByTime(50);
		expect((await actions.press(archived, 'delete')).kind).not.toBe('done');
		expect(sent).toEqual([]);
		// A cancel before CONFIRM_MIN_MS: the new arm waits its own CONFIRM_MIN_MS, not the rest of the old one.
		actions.disarm();
		expect((await actions.press(archived, 'delete')).kind).toBe('armed');
		vi.advanceTimersByTime(CONFIRM_MIN_MS - 100);
		actions.disarm();
		expect((await actions.press(archived, 'delete')).kind).toBe('armed');
		vi.advanceTimersByTime(150);
		expect((await actions.press(archived, 'delete')).kind).not.toBe('done');
		expect(sent).toEqual([]);
		vi.advanceTimersByTime(CONFIRM_MIN_MS);
		expect((await actions.press(archived, 'delete')).kind).toBe('done');
		expect(sent).toEqual(['delete old-1']);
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
		const archive = createLiveList('archived', page([archived]), () => {}, undefined);
		await pressRow(actions, archive, archived, 'delete');
		vi.advanceTimersByTime(CONFIRM_MIN_MS);
		const error = await pressRow(actions, archive, archived, 'delete');
		expect(error?.code).toBe('NOT_ARCHIVED');
		expect(archive.snapshot.items.map((i) => i.slug)).toEqual(['old-1']);

		const main = createLiveList('live', page([item('live-1')]), () => {}, undefined);
		const failed = await pressRow(actions, main, item('live-1'), 'archive');
		expect(failed?.code).toBe('STORE_ERROR');
		expect(main.snapshot.items.map((i) => i.slug)).toEqual(['live-1']);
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
				view: 'gallery', repo: 'repo-a', filter: 'Title', new: '1', page: '2'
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

	it('marks a row that the archive page restored: the restore asks the band read that names it', async () => {
		const band = fakeBand(['a']);
		await band.reader.refresh();
		const restored = item('r', { archived: true });
		const archive = createLiveList('archived', page([restored]), () => {}, band.reader, () => '', {
			listItems: async () => ({ ok: true, value: page([]) }),
			getState: async () => ({ ok: true, value: { state: 'state-2', count: 1 } })
		});
		const actions = createRowActions({ write: async (_action, slug) => ({ ok: true, value: { slug } }) });
		// The server: the restored artifact is back on the main list and not opened.
		band.unseen.push('r');
		await pressRow(actions, archive, restored, 'restore');
		await settle();
		expect(band.fresh()?.has('r')).toBe(true);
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
