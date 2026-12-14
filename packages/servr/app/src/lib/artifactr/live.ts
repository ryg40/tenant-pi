// A membership change can move a row across a page boundary. Re-read just this page, not a store-wide delta.
import type { ApiError, Result } from '../client/http.ts';
import {
	getArtifactrState, listArtifactrItems,
	type ArtifactrAction, type ArtifactrItem, type ArtifactrList, type ArtifactrPage, type ArtifactrState
} from '../client/artifactr.ts';
import type { BandContext } from '../client/shell.ts';
import type { RowActions } from './list.ts';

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

	async function reload() {
		const mine = ++generation;
		loading = true;
		const result = await reads.listItems(list, query());
		if (mine !== generation) return;
		loading = false;
		if (!result.ok) {
			snapshot = { ...snapshot, error: result.error };
		} else {
			if (snapshot.state !== result.value.state) band?.refresh();
			snapshot = { ...result.value, error: null };
		}
		onChange(snapshot);
	}

	function watchKey(value: { state: string; archiveState?: string }) {
		return list === 'archived' ? value.archiveState ?? value.state : value.state;
	}

	async function poll() {
		if (busy || loading || (typeof document !== 'undefined' && document.hidden)) return;
		busy = true;
		try {
			const mine = generation;
			const state = await reads.getState();
			if (state.ok && mine === generation && watchKey(state.value) !== watchKey(snapshot)) await reload();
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
		removed(slug: string) {
			// Drop only after the server confirmed a write. Refill the page even if the next poll is minutes away.
			snapshot = { ...snapshot, items: snapshot.items.filter((item) => item.slug !== slug) };
			onChange(snapshot);
			band?.refresh();
			void reload();
		},
		start() {
			if (list === 'live') band?.sync();
			const timer = setInterval(poll, POLL_MS);
			const onVisible = () => {
				if (!document.hidden) void poll();
			};
			document.addEventListener('visibilitychange', onVisible);
			return () => {
				generation++;
				clearInterval(timer);
				document.removeEventListener('visibilitychange', onVisible);
			};
		}
	};
}

// One click on a row action of a page: the row leaves the list only after a write that succeeded. A failed write
// (for example 409 NOT_ARCHIVED) leaves the row and gives its typed error for the note of the page.
export async function pressRow(
	actions: RowActions,
	list: { removed(slug: string, action: ArtifactrAction): void },
	item: ArtifactrItem,
	action: ArtifactrAction
): Promise<ApiError | null> {
	const result = await actions.press(item, action);
	if (result.kind === 'done') list.removed(item.slug, action);
	return result.kind === 'failed' ? result.error : null;
}
