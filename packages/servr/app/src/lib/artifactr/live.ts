// A membership change can move a row across a page boundary. Re-read just this page, not a store-wide delta.
import type { ApiError, Result } from '../client/http.ts';
import {
	getArtifactrState, listArtifactrItems,
	type ArtifactrItem, type ArtifactrList, type ArtifactrPage, type ArtifactrState
} from '../client/artifactr.ts';
import type { BandContext } from '../client/shell.ts';

export const POLL_MS = 3000;
export type LiveSnapshot = ArtifactrPage & { error: ApiError | null };

export type LiveReads = {
	listItems: (list: ArtifactrList, query: string) => Promise<Result<ArtifactrPage>>;
	getState: () => Promise<Result<ArtifactrState>>;
};

export function createLiveList(
	list: ArtifactrList,
	first: ArtifactrPage,
	onChange: (snapshot: LiveSnapshot) => void,
	band: Pick<BandContext, 'refresh' | 'sync'> | undefined,
	query: () => string = () => '',
	reads: LiveReads = { listItems: listArtifactrItems, getState: getArtifactrState }
) {
	let snapshot: LiveSnapshot = { ...first, error: null };
	let generation = 0;
	let busy = false;
	let loading = false;
	let stopped = false;

	async function reload() {
		// A batch can finish after tab navigation. Do not publish its old query into the new tab.
		if (stopped) return;
		const mine = ++generation;
		loading = true;
		const requested = query();
		const result = await reads.listItems(list, requested);
		if (mine !== generation) return;
		loading = false;
		if (requested !== query()) return;
		if (!result.ok) {
			snapshot = { ...snapshot, error: result.error };
		} else {
			if (snapshot.state !== result.value.state) band?.refresh();
			snapshot = { ...result.value, error: null };
		}
		onChange(snapshot);
	}

	function changed(value: ArtifactrState) {
		if (list === 'live' || !value.archiveState) return value.state !== snapshot.state;
		// A live arrival changes the tab count. A new live thumbnail needs no archive reload.
		return value.archiveState !== snapshot.archiveState || value.count !== snapshot.counts.live + snapshot.counts.archived;
	}

	async function poll() {
		if (busy || loading || (typeof document !== 'undefined' && document.hidden)) return;
		busy = true;
		try {
			const mine = generation;
			const state = await reads.getState();
			if (state.ok && mine === generation && changed(state.value)) await reload();
		} finally {
			busy = false;
		}
	}

	return {
		get snapshot() {
			return snapshot;
		},
		poll,
		reload,
		async written() {
			band?.refresh();
			await reload();
		},
		start() {
			if (list === 'live') band?.sync();
			const timer = setInterval(poll, POLL_MS);
			const onVisible = () => {
				if (!document.hidden) void poll();
			};
			document.addEventListener('visibilitychange', onVisible);
			return () => {
				stopped = true;
				generation++;
				clearInterval(timer);
				document.removeEventListener('visibilitychange', onVisible);
			};
		}
	};
}

// The badge contains slugs only. Resolve their titles and versions before a cross-page selection.
// Read a bounded set of pages, never taking another slug to fill a gap after a concurrent change.
export async function readTargets(list: ArtifactrList, slugs: ReadonlySet<string>, newOnly = false) {
	const found = new Map<string, ArtifactrItem>();
	let pages = 1;
	for (let page = 1; page <= pages && found.size < slugs.size; page++) {
		const result = await listArtifactrItems(list, (newOnly ? 'new=1&' : '') + 'page=' + page);
		if (!result.ok) return result;
		if (page === 1) pages = result.value.pages;
		for (const item of result.value.items) {
			if (slugs.has(item.slug) && !found.has(item.slug)) found.set(item.slug, item);
		}
	}
	return { ok: true, value: found } as const;
}
