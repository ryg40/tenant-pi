// The page options and row actions of the Artifactr app. The server sorts and filters before it cuts a page.
import type { ApiError, Result } from '../client/http.ts';
import type { ArtifactrAction, ArtifactrItem, ArtifactrWrite } from '../client/artifactr.ts';

// ---------------------------------------------------------------------------
// The app requests creation order explicitly. The API default for older live clients remains last change.
// ---------------------------------------------------------------------------
export const COLUMNS = ['created', 'name', 'type', 'repo', 'updated', 'size'] as const;
export type Column = (typeof COLUMNS)[number];
export const COLUMN_LABELS: Record<Column, string> = {
	created: 'Created',
	name: 'Name',
	type: 'Type',
	repo: 'Repo',
	updated: 'Updated',
	size: 'Size'
};

export type View = {
	gallery: boolean;
	grouped: boolean;
	column: Column;
	direction: 'ascending' | 'descending';
	words: string;
	// null: all repos. An empty name: no repo.
	repo: string | null;
	// "New only": only the rows with the mark "New".
	newOnly: boolean;
	page: number;
};

export function fromFragment(hash: string, archived = false): View {
	const params = new URLSearchParams(hash.replace(/^#/, ''));
	const sort = params.get('sort') ?? '';
	return {
		gallery: !archived && params.get('view') === 'gallery',
		grouped: params.get('group') === 'repo',
		column: (COLUMNS as readonly string[]).includes(sort) ? (sort as Column) : 'created',
		direction: params.get('dir') === 'asc' ? 'ascending' : 'descending',
		words: params.get('filter') ?? '',
		repo: params.get('repo'),
		newOnly: !archived && params.get('new') === '1',
		page: Number(params.get('page')) || 1
	};
}

export function toFragment(view: View): string {
	const params = new URLSearchParams();
	if (view.gallery) params.set('view', 'gallery');
	if (view.grouped) params.set('group', 'repo');
	else {
		params.set('sort', view.column);
		if (view.direction === 'ascending') params.set('dir', 'asc');
	}
	if (view.repo !== null) params.set('repo', view.repo);
	if (view.words) params.set('filter', view.words);
	if (view.newOnly) params.set('new', '1');
	if (view.page > 1) params.set('page', String(view.page));
	return params.toString();
}

// ---------------------------------------------------------------------------
// Selection holds the metadata shown to the reader, even on another page. Never select by array index.
// ---------------------------------------------------------------------------
export type Selection = ReadonlyMap<string, ArtifactrItem>;
export function checkRows(checked: Selection, rows: readonly ArtifactrItem[], on: boolean): Selection {
	const next = new Map(checked);
	for (const row of rows) {
		if (!on) next.delete(row.slug);
		else if (!next.has(row.slug)) next.set(row.slug, row);
	}
	return next;
}

export function range(rows: readonly ArtifactrItem[], anchor: string | null, row: ArtifactrItem) {
	const start = rows.findIndex((item) => item.slug === anchor);
	const end = rows.findIndex((item) => item.slug === row.slug);
	return start < 0 || end < 0 ? [row] : rows.slice(Math.min(start, end), Math.max(start, end) + 1);
}

export function sameTarget(item: ArtifactrItem, current: ArtifactrItem | undefined) {
	return current?.slug === item.slug && current.version === item.version && current.moveId === item.moveId &&
		current.archived === item.archived && (item.moveId !== '' || current.archivedAt === item.archivedAt);
}

export const CONFIRM_MIN_MS = 500;
const REPEAT_MS = 500;
export type Failure = { item: ArtifactrItem; code: string };
export type Outcome = { action: ArtifactrAction; success: ArtifactrItem[]; failed: Failure[] };
// The refusal of an item with an interrupted replacement. A retry gets it again: only `artifactr upload FILE
// --replace SLUG` in a shell repairs the item.
export const REPAIR_CODE = 'REPLACE_INTERRUPTED';
export const retryable = (outcome: Outcome) => outcome.failed.filter(({ code }) => code !== REPAIR_CODE);
// The failures that a retry of `outcome` does not send again. The new outcome keeps them, with their repair text.
export const kept = (outcome: Outcome) => outcome.failed.filter(({ code }) => code === REPAIR_CODE);

function errorCode(error: ApiError) {
	if (error.kind === 'network' || error.kind === 'decode' || (!error.code && (error.status ?? 0) >= 500)) {
		return 'UNKNOWN';
	}
	return error.code ?? String(error.status ?? error.kind);
}

export type ActionState = { checked: Selection; result?: Outcome; guarded?: boolean };

// The page renders this state. Clearing checks never cancels a sent write or hides its result.
export function createActions(
	write: (action: ArtifactrAction, item: ArtifactrItem) => Promise<Result<ArtifactrWrite>>,
	state: ActionState = { checked: new Map() }
) {
	let pending: readonly ArtifactrItem[] = [];
	// The failures of a retried outcome that the next outcome keeps (kept), also over the confirmation of a delete.
	let carried: Failure[] = [];
	let guardTimer: ReturnType<typeof setTimeout> | undefined;
	let timer: ReturnType<typeof setTimeout> | undefined;
	let ready = false;
	let busy = false;

	// A fast reply can put another row or the opposite Undo under the same tap.
	function guard() {
		clearTimeout(guardTimer);
		state.guarded = true;
		guardTimer = setTimeout(() => (state.guarded = false), REPEAT_MS);
	}

	function cancel() {
		clearTimeout(timer);
		pending = [];
		carried = [];
		ready = false;
	}

	async function send(action: ArtifactrAction, targets: readonly ArtifactrItem[], keep: Failure[] = []): Promise<Outcome> {
		busy = true;
		const result: Outcome = { action, success: [], failed: [] };
		try {
			for (const item of targets) {
				const reply = await write(action, item);
				if (!reply.ok || reply.value.slug !== item.slug) {
					result.failed.push({ item, code: reply.ok ? 'UNKNOWN' : errorCode(reply.error) });
				} else if (action === 'archive' || action === 'restore') {
					// Undo must name our move, never the latest move seen by a subsequent read.
					const moveId = reply.value.moveId;
					if (!moveId || moveId === item.moveId) result.failed.push({ item, code: 'UNKNOWN' });
					else result.success.push({ ...item, archived: action === 'archive', moveId });
				} else result.success.push(item);
			}
			result.failed.push(...keep);
			// Failures retain only their original checks. Never reselect a row after Clear or a refresh.
			state.checked = checkRows(state.checked, result.success, false);
			state.result = result;
			return result;
		} finally {
			busy = false;
		}
	}

	// `keep`: the failures of a retried outcome that the new outcome keeps (kept).
	function start(action: ArtifactrAction, items: readonly ArtifactrItem[] = [...state.checked.values()], keep: Failure[] = []) {
		if (busy || pending.length || state.guarded || !items.length) return;
		const targets = [...new Map(items.map((item) => [item.slug, item])).values()];
		if (action === 'delete' && targets.some((item) => !item.archived)) return;
		guard();
		if (action !== 'delete') return send(action, targets, keep);
		pending = targets;
		carried = keep;
		timer = setTimeout(() => (ready = true), CONFIRM_MIN_MS);
	}

	return {
		get pending() { return pending; },
		cancel,
		check(rows: readonly ArtifactrItem[], on: boolean) {
			state.checked = checkRows(state.checked, rows, on);
		},
		clear() {
			state.checked = new Map();
		},
		refresh(rows: readonly ArtifactrItem[], archiveChanged: boolean) {
			const changed = rows.filter((row) => {
				const old = state.checked.get(row.slug);
				return old && !sameTarget(old, row);
			});
			if (changed.length) state.checked = checkRows(state.checked, changed, false);
			// With off-page targets, a changed archive hash means we can no longer verify every target.
			const stale = pending.some((old) => {
				const row = rows.find((item) => item.slug === old.slug);
				return row ? !sameTarget(old, row) : archiveChanged;
			});
			if (stale) cancel();
			return { stale, changed };
		},
		start,
		single(action: ArtifactrAction, item: ArtifactrItem) {
			return start(action, [item]);
		},
		confirm() {
			if (!ready || busy || !pending.length) return;
			const targets = pending, keep = carried;
			guard();
			cancel();
			return send('delete', targets, keep);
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
