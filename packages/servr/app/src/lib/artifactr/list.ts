// The page options and row actions of the Artifactr app. The server sorts and filters before it cuts a page.
import type { ApiError, Result } from '../client/http.ts';
import type { ArtifactrAction, ArtifactrItem } from '../client/artifactr.ts';

// ---------------------------------------------------------------------------
// The query (also accepted from an old fragment): view, sort, dir, filter, repo, new and page. Default: the table,
// the last change first and no filter.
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
	// "New only": only the rows with the mark "New".
	newOnly: boolean;
	page: number;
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
		repo: params.get('repo'),
		newOnly: params.get('new') === '1',
		page: Number(params.get('page')) || 1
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
	if (view.newOnly) params.set('new', '1');
	if (view.page > 1) params.set('page', String(view.page));
	return params.toString();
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
