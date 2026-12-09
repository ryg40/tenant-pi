import type { TravelrInitiativeState, TravelrStage } from '../client/travelr.ts';

const CONTROL_CHARS = /[\x00-\x1f\x7f]/;
const DATE_ONLY = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;

export const ACTIVE_STAGES: readonly { key: TravelrStage; label: string; slug: string }[] = [
	{ key: 'idea', label: 'Idea', slug: 'idea' },
	{ key: 'planned', label: 'Planned', slug: 'planned' },
	{ key: 'in progress', label: 'In progress', slug: 'in-progress' },
	{ key: 'merged', label: 'Merged', slug: 'merged' },
	{ key: 'released', label: 'Released', slug: 'released' }
];

const STAGE_META: Record<TravelrStage, { label: string; slug: string }> = {
	idea: { label: 'Idea', slug: 'idea' },
	planned: { label: 'Planned', slug: 'planned' },
	'in progress': { label: 'In progress', slug: 'in-progress' },
	merged: { label: 'Merged', slug: 'merged' },
	released: { label: 'Released', slug: 'released' },
	parked: { label: 'Parked', slug: 'parked' },
	dropped: { label: 'Dropped', slug: 'dropped' }
};

export const BAR_ORDER: readonly TravelrStage[] = [
	'released',
	'merged',
	'in progress',
	'planned',
	'idea',
	'parked',
	'dropped'
];

export const ACTIVE_STAGE_INDEX: Partial<Record<TravelrStage, number>> = {
	idea: 0,
	planned: 1,
	'in progress': 2,
	merged: 3,
	released: 4
};

const STATE_LABELS: Record<TravelrInitiativeState, { slug: string; label: string }> = {
	moving: { slug: 'moving', label: 'Moving' },
	still: { slug: 'still', label: 'Still' },
	'nearly done': { slug: 'nearly-done', label: 'Nearly done' },
	'just started': { slug: 'just-started', label: 'Just started' }
};

export function stageMeta(stage: TravelrStage): { label: string; slug: string } {
	return STAGE_META[stage];
}

export function stateMeta(state: TravelrInitiativeState | null): { slug: string; label: string } | null {
	return state ? STATE_LABELS[state] : null;
}

/** Return value when it is an http(s) URL or a single-slash relative path without control characters, else null. */
export function safeHref(value: string | null | undefined): string | null {
	if (typeof value !== 'string' || !value || CONTROL_CHARS.test(value)) return null;
	if (value.startsWith('https://') || value.startsWith('http://')) {
		try {
			const parsed = new URL(value);
			return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? value : null;
		} catch {
			return null;
		}
	}
	if (value.startsWith('/') && !value.startsWith('//') && !value.startsWith('/\\')) {
		return value;
	}
	return null;
}

export function isExternalHref(href: string): boolean {
	return href.startsWith('https://') || href.startsWith('http://');
}

export function parseMoment(value: string | null | undefined): number | null {
	if (!value) return null;
	if (DATE_ONLY.test(value)) {
		const ts = Date.parse(`${value}T12:00:00Z`);
		return Number.isNaN(ts) ? null : ts;
	}
	const ts = Date.parse(value);
	return Number.isNaN(ts) ? null : ts;
}

export function formatExact(value: string | null | undefined): string {
	const ts = parseMoment(value);
	if (ts === null) return 'unknown time';
	const d = new Date(ts);
	const pad = (n: number) => String(n).padStart(2, '0');
	return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC`;
}

export function formatDateShort(value: string | null | undefined): string {
	if (!value) return '';
	if (DATE_ONLY.test(value)) return value;
	const ts = parseMoment(value);
	if (ts === null) return '';
	return new Date(ts).toISOString().slice(0, 10);
}

export function formatAge(value: string | null | undefined, nowMs = Date.now()): string {
	const ts = parseMoment(value);
	if (ts === null) return 'unknown';
	const seconds = Math.max(0, Math.round((nowMs - ts) / 1000));
	if (seconds < 60) return 'just now';
	const minutes = Math.round(seconds / 60);
	if (minutes < 60) return `${minutes}m ago`;
	const hours = Math.round(minutes / 60);
	if (hours < 48) return `${hours}h ago`;
	const days = Math.round(hours / 24);
	return `${days}d ago`;
}

export function formatCompactAge(value: string | null | undefined, nowMs = Date.now()): string {
	const ts = parseMoment(value);
	if (ts === null) return 'unknown';
	const minutes = Math.max(1, Math.round((nowMs - ts) / 60000));
	if (minutes < 60) return `${minutes}m`;
	const hours = Math.round(minutes / 60);
	if (hours < 48) return `${hours}h`;
	const days = Math.round(hours / 24);
	return `${days}d`;
}

export function plural(count: number, one: string, many?: string): string {
	return `${count} ${count === 1 ? one : (many ?? `${one}s`)}`;
}
