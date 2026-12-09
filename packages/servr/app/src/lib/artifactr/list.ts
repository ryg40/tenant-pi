// The list rules of the Artifactr app page, in plain TypeScript: the view state of the URL fragment, the sort, the
// filter, the repo list, the merge of a changes answer and the row actions. They keep the rules of the classic page
// (packages/servr/server/web/index.js and archive.js).
import type { ApiError, Result } from '../client/http.ts';
import type { ArtifactrAction, ArtifactrChanges, ArtifactrItem, ArtifactrList } from '../client/artifactr.ts';

// ---------------------------------------------------------------------------
// The view state: #view=gallery&sort=<column>&dir=asc|desc&filter=<text>&repo=<name>. No fragment: the table, the
// last change first and no filter.
// ---------------------------------------------------------------------------
export const COLUMNS = ['name', 'type', 'repo', 'updated', 'size'] as const;
export type Column = (typeof COLUMNS)[number];
export const COLUMN_LABELS: Record<Column, string> = {
	name: 'Name',
	type: 'Type',
	repo: 'Repo',
	updated: 'Updated',
	size: 'Size'
};

export type View = {
	gallery: boolean;
	column: Column;
	direction: 'ascending' | 'descending';
	words: string;
	// null: all repos. An empty name: no repo.
	repo: string | null;
};

export function fromFragment(hash: string): View {
	const params = new URLSearchParams(hash.replace(/^#/, ''));
	const sort = params.get('sort') ?? '';
	return {
		gallery: params.get('view') === 'gallery',
		// Also an old sort=created.
		column: (COLUMNS as readonly string[]).includes(sort) ? (sort as Column) : 'updated',
		direction: params.get('dir') === 'asc' ? 'ascending' : 'descending',
		words: params.get('filter') ?? '',
		repo: params.get('repo')
	};
}

export function toFragment(view: View): string {
	const params = new URLSearchParams();
	if (view.gallery) params.set('view', 'gallery');
	if (view.column !== 'updated' || view.direction !== 'descending') {
		params.set('sort', view.column);
		params.set('dir', view.direction === 'ascending' ? 'asc' : 'desc');
	}
	if (view.repo !== null) params.set('repo', view.repo);
	if (view.words) params.set('filter', view.words);
	return params.toString();
}

// ---------------------------------------------------------------------------
// The sort and the filter
// ---------------------------------------------------------------------------
// The machine key of a column, as the data-sort value of a cell of the classic page.
function sortKey(item: ArtifactrItem, column: Column): string | number {
	switch (column) {
		case 'name':
			return item.title.toLowerCase();
		case 'type':
			return item.type;
		case 'repo':
			return item.repo.toLowerCase();
		case 'updated':
			return item.updated ?? item.created;
		case 'size':
			return item.size;
	}
}

// A stable sort: equal keys keep the order of the server (the Updated column, then the slug).
export function sortItems(items: readonly ArtifactrItem[], view: View): ArtifactrItem[] {
	const sign = view.direction === 'ascending' ? 1 : -1;
	const keyed = items.map((item) => [sortKey(item, view.column), item] as const);
	keyed.sort(([x], [y]) => (x < y ? -sign : x > y ? sign : 0));
	return keyed.map(([, item]) => item);
}

// Each word of the filter must match. A word `repo:<name>` (or `repo:"<name>"` for a name with spaces) matches only
// the repo of that name; each other word matches a part of the title, the file name, the repo or the type. The case
// does not count.
export function filterItems(items: readonly ArtifactrItem[], view: View): ArtifactrItem[] {
	const words = view.words.toLowerCase().match(/repo:"[^"]*"|\S+/g) ?? [];
	const matches = (item: ArtifactrItem, word: string) => {
		if (!word.startsWith('repo:')) {
			return [item.title, item.file, item.repo, item.type].join(' ').toLowerCase().includes(word);
		}
		const quoted = /^repo:"(.*)"$/.exec(word);
		return item.repo.toLowerCase() === (quoted ? quoted[1] : word.slice('repo:'.length));
	};
	return items.filter(
		(item) => (view.repo === null || item.repo === view.repo) && words.every((word) => matches(item, word))
	);
}

// The repo list: the names in their order, then "No repo"; each with its count.
export function repoOptions(items: readonly ArtifactrItem[]): { name: string; label: string }[] {
	const counts = new Map<string, number>();
	for (const item of items) counts.set(item.repo, (counts.get(item.repo) ?? 0) + 1);
	const names = Array.from(counts.keys())
		.filter(Boolean)
		.sort((a, b) => a.localeCompare(b));
	if (counts.has('')) names.push('');
	return names.map((name) => ({ name, label: `${name || 'No repo'} (${counts.get(name)})` }));
}

// ---------------------------------------------------------------------------
// The live refresh
// ---------------------------------------------------------------------------
// The list after a changes answer: a removed slug leaves, a changed item replaces its row or leaves the list when it
// moved to the other list, and a new item of this list comes first. null: the answer is a reset, so the page reads
// its list again.
export function mergeChanges(
	items: readonly ArtifactrItem[],
	changes: ArtifactrChanges,
	list: ArtifactrList
): ArtifactrItem[] | null {
	if (changes.reset) return null;
	const archived = list === 'archived';
	const gone = new Set(changes.removed);
	const changed = new Map(changes.changed.map((item) => [item.slug, item]));
	const seen = new Set<string>();
	const kept: ArtifactrItem[] = [];
	for (const item of items) {
		if (gone.has(item.slug)) continue;
		const next = changed.get(item.slug);
		if (next) {
			seen.add(item.slug);
			if (next.archived === archived) kept.push(next);
		} else {
			kept.push(item);
		}
	}
	const added = changes.changed.filter(
		(item) => !seen.has(item.slug) && !gone.has(item.slug) && item.archived === archived
	);
	return [...added, ...kept];
}

// ---------------------------------------------------------------------------
// The row actions: Archive on the main list, Restore and Delete on the archive.
// ---------------------------------------------------------------------------
// A Delete sends its write only on a second click within ARM_MS, and only for an archived item. The first click arms
// it; the time limit, or a click elsewhere (disarm), disarms it. A second click sooner than CONFIRM_MIN_MS after the
// arm writes nothing and keeps the arm, so a double tap does not delete. hold() ends the time limit of the armed item:
// the archive page holds the arm while its confirm dialog is open.
export const ARM_MS = 4000;
export const CONFIRM_MIN_MS = 500;

export type PressResult =
	| { kind: 'armed' }
	| { kind: 'refused' }
	| { kind: 'busy' }
	| { kind: 'done' }
	| { kind: 'failed'; error: ApiError };

export type RowActions = {
	readonly armed: string | null;
	disarm(): void;
	hold(): void;
	press(item: ArtifactrItem, action: ArtifactrAction): Promise<PressResult>;
};

export function createRowActions(options: {
	write: (action: ArtifactrAction, slug: string) => Promise<Result<unknown>>;
	onArmed?: (slug: string | null) => void;
	armMs?: number;
}): RowActions {
	let armed: string | null = null;
	let timer: ReturnType<typeof setTimeout> | undefined;
	// True from CONFIRM_MIN_MS after the arm. A timer and no clock, so a change of the system time does not count.
	let ready = false;
	let readyTimer: ReturnType<typeof setTimeout> | undefined;
	const busy = new Set<string>();
	const arm = (slug: string | null) => {
		clearTimeout(timer);
		clearTimeout(readyTimer);
		armed = slug;
		ready = false;
		if (slug !== null) {
			timer = setTimeout(() => arm(null), options.armMs ?? ARM_MS);
			readyTimer = setTimeout(() => (ready = true), CONFIRM_MIN_MS);
		}
		options.onArmed?.(slug);
	};
	return {
		get armed() {
			return armed;
		},
		disarm() {
			if (armed !== null) arm(null);
		},
		hold() {
			clearTimeout(timer);
		},
		async press(item, action) {
			if (busy.has(item.slug)) return { kind: 'busy' };
			if (action === 'delete') {
				if (!item.archived) return { kind: 'refused' };
				if (armed !== item.slug) {
					arm(item.slug);
					return { kind: 'armed' };
				}
				// Too soon after the arm: no write, and the arm stays.
				if (!ready) return { kind: 'armed' };
			}
			if (armed !== null) arm(null);
			busy.add(item.slug);
			try {
				const result = await options.write(action, item.slug);
				return result.ok ? { kind: 'done' } : { kind: 'failed', error: result.error };
			} finally {
				busy.delete(item.slug);
			}
		}
	};
}

// ---------------------------------------------------------------------------
// The shown values
// ---------------------------------------------------------------------------
export function humanSize(size: number): string {
	if (size < 1024) return `${size} B`;
	if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KiB`;
	return `${(size / (1024 * 1024)).toFixed(1)} MiB`;
}

// The short type word of the static tile: the file extension of the type.
export const TILES: Record<ArtifactrItem['type'], string> = { HTML: 'HTML', Markdown: 'MD', Other: 'FILE' };

const LOCAL = new Intl.DateTimeFormat('en-CA', {
	year: 'numeric',
	month: '2-digit',
	day: '2-digit',
	hour: '2-digit',
	minute: '2-digit',
	second: '2-digit',
	hourCycle: 'h23'
});

// A UTC time in the local time zone of the browser, as YYYY-MM-DD HH:MM:SS.
export function localTime(iso: string): string {
	const date = new Date(iso);
	if (Number.isNaN(date.getTime())) return iso;
	const part = Object.fromEntries(LOCAL.formatToParts(date).map((entry) => [entry.type, entry.value]));
	return `${part.year}-${part.month}-${part.day} ${part.hour}:${part.minute}:${part.second}`;
}

export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;
