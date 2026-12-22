import { getJson, type RequestOptions, type Result } from './http.ts';

// The shell checks the login answer by hand so no Effect import enters the shell bundle.
// `appPages`: the sections that the server serves from this app; each other section gets a full-load link.
export type Session = { user: string; role: 'admin' | 'viewer'; appPages: readonly string[] };

export function decodeSession(input: unknown): Session {
	if (typeof input !== 'object' || input === null) {
		throw new Error('The login answer is not an object.');
	}
	const value = input as { user?: unknown; role?: unknown; appPages?: unknown };
	if (typeof value.user !== 'string' || (value.role !== 'admin' && value.role !== 'viewer')) {
		throw new Error('The login answer has an unexpected shape.');
	}
	const pages = value.appPages;
	if (!Array.isArray(pages) || !pages.every((name) => typeof name === 'string')) {
		throw new Error('The login answer has no list of app pages.');
	}
	return { user: value.user, role: value.role, appPages: pages };
}

export const getSession = (options?: RequestOptions) => getJson('/api/v1/session', decodeSession, options);

// The sections of the band. A new app page adds `id` to APP_PAGE_NAMES on the server; the list here stays the same.
// `head`: a section with its own head and policy (for example Chatr, when present, with its own theme controller and
// PWA links). A soft link stays inside one head; a link to a section of another head loads in full, so the server
// sends the head and the policy of that section.
// `group`: the group of the band, Live or Preview (section_links in servr_server.py draws the same groups).
declare const __SERVR_HAS_CHAT__: boolean | undefined;
const HAS_CHAT = typeof __SERVR_HAS_CHAT__ === 'undefined' || __SERVR_HAS_CHAT__ !== false;

export type SectionGroupName = 'Live' | 'Preview';
export type Section = {
	id: string;
	href: string;
	label: string;
	prefix: string;
	group: SectionGroupName;
	head?: 'chat';
};
export const SECTIONS: readonly Section[] = [
	{ id: 'artifactr', href: '/artifactr', label: 'Artifactr', prefix: '/artifactr', group: 'Live' },
	{ id: 'walkr', href: '/walkr', label: 'Walkr', prefix: '/walkr', group: 'Live' },
	...(HAS_CHAT ? [{ id: 'chat', href: '/chat', label: 'Commandr', prefix: '/chat', group: 'Live' as const, head: 'chat' as const }] : []),
	{ id: 'configuratr', href: '/configuratr', label: 'Configuratr', prefix: '/configuratr', group: 'Preview' },
	{ id: 'travelr', href: '/travelr', label: 'Travelr', prefix: '/travelr', group: 'Preview' },
	{ id: 'memory', href: '/memory/', label: 'Memory', prefix: '/memory', group: 'Preview' }
];
export const SECTION_GROUPS: readonly SectionGroupName[] = ['Live', 'Preview'];

export type SectionLink = Section & { soft: boolean; current: boolean };
export type SectionGroup = { name: SectionGroupName; links: SectionLink[] };

// The links of the band. A section that `appPages` names is a soft link inside the app when it has the head of the
// current page; each other section is a full-load link, so the server answers its classic page (the rollback: remove
// the name from appPages) or the page with its own head. No session answer: every link loads in full.
export function sectionLinks(appPages: readonly string[] | null, pathname: string): SectionLink[] {
	const inSection = (section: Section) => pathname === section.prefix || pathname.startsWith(section.prefix + '/');
	const head = SECTIONS.find(inSection)?.head;
	return SECTIONS.map((section) => ({
		...section,
		soft: appPages !== null && appPages.includes(section.id) && section.head === head,
		current: inSection(section)
	}));
}

// The links of the band in their groups, in the order of SECTION_GROUPS.
export const sectionGroups = (links: readonly SectionLink[]): SectionGroup[] =>
	SECTION_GROUPS.map((name) => ({ name, links: links.filter((link) => link.group === name) }));

// True on a page of a section with the Chatr head (the band of Chatr: no theme list, and none on the serve host).
export const isChatPath = (pathname: string): boolean => pathname === '/chat' || pathname.startsWith('/chat/');

// The count badges on the links of the band (GET /api/v1/band/counts, band_counts_read of servr_server.py): the
// artifacts that the user has not opened and the Walkr sessions that wait for the owner. Each count has the label
// of its badge from the server, so this band and the server-drawn bands (web/band-counts.js) show the same text.
// `slugs` (Artifactr only): the artifacts that the count counts, the rows with the mark "New" of the Artifactr list.
export type BandCount = { count: number; label: string; slugs?: readonly string[] };
export type BandCounts = Readonly<Record<string, BandCount>>;

export function decodeBandCounts(input: unknown): BandCounts {
	const counts = typeof input === 'object' && input !== null ? (input as { counts?: unknown }).counts : undefined;
	if (typeof counts !== 'object' || counts === null) {
		throw new Error('The counts answer has no counts.');
	}
	const kept: Record<string, BandCount> = {};
	for (const [id, entry] of Object.entries(counts)) {
		const value = entry as { count?: unknown; label?: unknown; slugs?: unknown } | null;
		if (value && Number.isInteger(value.count) && typeof value.label === 'string') {
			const slugs = value.slugs;
			const named = Array.isArray(slugs) && slugs.every((slug) => typeof slug === 'string');
			kept[id] = named ? { count: value.count as number, label: value.label, slugs } : { count: value.count as number, label: value.label };
		}
	}
	return kept;
}

// The layout gives each page the band read under this context key: the last counts, so the Artifactr list marks its
// rows from the same read as the badge; refresh(), so a list whose rows changed gets a new read at once; and sync(),
// so the main list that opens under a running layout gets a read as new as its rows (createBandReader).
export const BAND_COUNTS_CONTEXT = Symbol('band-counts');
export type BandContext = { counts: () => BandCounts | null; refresh: () => void; sync: () => void };

// The slugs of the rows with the mark "New": the `slugs` of the Artifactr count, or null when the band has no such
// read (no session, a failed read): then no row has the mark. With the same slugs as `previous` it gives `previous`,
// so a read that changes no mark changes no row and keeps the preview of the page.
export const newSlugs = (
	counts: BandCounts | null,
	previous: ReadonlySet<string> | null = null
): ReadonlySet<string> | null => {
	const slugs = counts?.artifactr?.slugs;
	if (!slugs) return null;
	const same = previous !== null && previous.size === slugs.length && slugs.every((slug) => previous.has(slug));
	return same ? previous : new Set(slugs);
};

// One read with no retry: the band reads again in a minute.
export const getBandCounts = (options?: RequestOptions) =>
	getJson('/api/v1/band/counts', decodeBandCounts, { delays: [], ...options });

// The badge of the section `id`: none for a count of 0, a count that the answer leaves out or a failed read (null).
export const sectionBadge = (id: string, counts: BandCounts | null): BandCount | null => {
	const entry = counts?.[id];
	return entry && entry.count > 0 ? entry : null;
};

// The band reads the counts this often while the page is visible.
export const BAND_COUNTS_MS = 60_000;

// The band read of the layout: on start, every BAND_COUNTS_MS while the page is visible, at once when the page is shown
// again, and on refresh(). A refresh during a read reads once more after it, so the last answer is not older than the
// change that asked it. A hidden page does not read. A failed read gives null: no badge and no mark.
export function createBandReader(
	onCounts: (counts: BandCounts | null) => void,
	read: () => Promise<Result<BandCounts>> = () => getBandCounts()
) {
	let alive = true;
	let busy = false;
	let again = false;
	const refresh = async (): Promise<void> => {
		if (!alive || (typeof document !== 'undefined' && document.hidden)) return;
		if (busy) {
			again = true;
			return;
		}
		busy = true;
		try {
			do {
				again = false;
				const result = await read();
				if (alive) onCounts(result.ok ? result.value : null);
			} while (again && alive);
		} finally {
			busy = false;
		}
	};
	return {
		refresh,
		// A read now, unless a read runs already: the page then takes the answer of that read. On the first load of a
		// page the read of start() runs at that time, so the page adds no second read.
		sync: async (): Promise<void> => {
			if (!busy) await refresh();
		},
		// Read now, every BAND_COUNTS_MS and when the page is shown again. Returns the stop function.
		start() {
			const shown = () => {
				if (!document.hidden) void refresh();
			};
			void refresh();
			const timer = setInterval(refresh, BAND_COUNTS_MS);
			document.addEventListener('visibilitychange', shown);
			return () => {
				alive = false;
				clearInterval(timer);
				document.removeEventListener('visibilitychange', shown);
			};
		}
	};
}
