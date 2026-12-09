import { getJson, type RequestOptions } from './http.ts';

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
// `head`: a section with its own head and policy (Chatr: CHAT_POLICY, its theme controller chat-theme.js and the PWA
// links of each host, servr_server.chat_app_head). A soft link stays inside one head; a link to a section of another
// head loads in full, so the server sends the head and the policy of that section.
// `group`: the group of the band, Live or Preview (section_links in servr_server.py draws the same groups).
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
	{ id: 'chat', href: '/chat', label: 'Chatr', prefix: '/chat', group: 'Live', head: 'chat' },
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
