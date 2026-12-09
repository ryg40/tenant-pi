// The list of one Artifactr app page and its live refresh: the first page comes from the route load, the next
// pages follow, and a poll of /api/state every POLL_MS (while the page is visible) asks the changes read when the
// state value changes. The classic page polls the same way (packages/servr/server/web/live.js).
import type { ApiError, Result } from '../client/http.ts';
import {
	getArtifactrChanges,
	getArtifactrState,
	listArtifactrItems,
	type ArtifactrAction,
	type ArtifactrChanges,
	type ArtifactrCounts,
	type ArtifactrItem,
	type ArtifactrList,
	type ArtifactrPage,
	type ArtifactrState
} from '../client/artifactr.ts';
import { mergeChanges, type RowActions } from './list.ts';

export const POLL_MS = 3000;

export type LiveSnapshot = {
	items: ArtifactrItem[];
	counts: ArtifactrCounts;
	retention: string;
	// The error of the last read of the list, or null.
	error: ApiError | null;
};

export type LiveReads = {
	listItems: (list: ArtifactrList, cursor: string | null) => Promise<Result<ArtifactrPage>>;
	getChanges: (since: string) => Promise<Result<ArtifactrChanges>>;
	getState: () => Promise<Result<ArtifactrState>>;
};

const READS: LiveReads = {
	listItems: (list, cursor) => listArtifactrItems(list, cursor),
	getChanges: (since) => getArtifactrChanges(since),
	getState: () => getArtifactrState()
};

export function createLiveList(
	list: ArtifactrList,
	first: ArtifactrPage,
	onChange: (snapshot: LiveSnapshot) => void,
	reads: LiveReads = READS
) {
	let snapshot: LiveSnapshot = {
		items: [...first.items],
		counts: first.counts,
		retention: first.retention,
		error: null
	};
	let known = first.state;
	// Each local write and each full read counts up: an answer that a newer change overtook is dropped.
	let generation = 0;
	// Each full read counts up: the next pages of an older read stop.
	let epoch = 0;
	let busy = false;

	const publish = (next: Partial<LiveSnapshot>) => {
		snapshot = { ...snapshot, ...next };
		onChange(snapshot);
	};

	// The pages after `cursor`, added at the end of the list. A slug that the list holds already stays once.
	async function readPages(cursor: string | null, mine: number) {
		while (cursor) {
			const result = await reads.listItems(list, cursor);
			if (mine !== epoch) return;
			if (!result.ok) {
				publish({ error: result.error });
				return;
			}
			const have = new Set(snapshot.items.map((item) => item.slug));
			const items = [...snapshot.items, ...result.value.items.filter((item) => !have.has(item.slug))];
			publish({ items, retention: result.value.retention, error: null });
			cursor = result.value.next;
		}
	}

	// The whole list again: after a reset answer.
	async function reload() {
		const mine = ++epoch;
		generation++;
		const result = await reads.listItems(list, null);
		if (mine !== epoch) return;
		if (!result.ok) {
			publish({ error: result.error });
			return;
		}
		known = result.value.state;
		publish({ items: [...result.value.items], counts: result.value.counts, retention: result.value.retention, error: null });
		await readPages(result.value.next, mine);
	}

	async function poll() {
		if (busy || (typeof document !== 'undefined' && document.hidden)) return;
		busy = true;
		try {
			const state = await reads.getState();
			if (!state.ok || state.value.state === known) return;
			const mine = generation;
			const since = known;
			const changes = await reads.getChanges(since);
			if (!changes.ok || mine !== generation || since !== known) return;
			const merged = mergeChanges(snapshot.items, changes.value, list);
			if (merged === null) {
				await reload();
				return;
			}
			known = changes.value.state;
			publish({ items: merged, counts: changes.value.counts, retention: changes.value.retention });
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
		// The pages after the first one.
		loadRest: () => readPages(first.next, epoch),
		// A write of this page succeeded: the row leaves the list at once. An older changes answer is dropped; the
		// next poll asks the change since the last known state, which holds this write too.
		removed(slug: string, action: ArtifactrAction) {
			generation++;
			const counts = { ...snapshot.counts };
			if (action === 'archive') {
				counts.live = Math.max(0, counts.live - 1);
				counts.archived += 1;
			} else {
				counts.archived = Math.max(0, counts.archived - 1);
				if (action === 'restore') counts.live += 1;
			}
			publish({ items: snapshot.items.filter((item) => item.slug !== slug), counts });
		},
		// Poll every POLL_MS while the page is visible, and at once when it shows again. Returns the stop function.
		start() {
			const timer = setInterval(poll, POLL_MS);
			const onVisible = () => {
				if (!document.hidden) void poll();
			};
			document.addEventListener('visibilitychange', onVisible);
			return () => {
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
