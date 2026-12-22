// The Chatr read of the app page: GET /api/v1/chat/terminals (ChatTerminals of packages/servr/api/openapi.json). Only
// the Chatr route chunk imports this module. The decoder is plain TypeScript, as the session decoder of the shell: the
// Effect Schema chunk (about 23 KB br) would take the first view of the phone over its 60 KB br mark.
import { getJson, type RequestOptions, type Result } from './http.ts';
import type { Session } from './shell.ts';

export const TERMINALS_PATH = '/api/v1/chat/terminals';

export type ChatPill = { tone: 'waiting' | 'working' | 'idle' | 'error'; label: string };
export type ChatLink = { href: string; words: string };
export type ChatSlot = { peek: boolean; badge: string; link: ChatLink | null };
export type ChatRow = {
	address: string;
	name: string;
	message: string;
	state: string;
	chat: string;
	waiting: boolean;
	linked: boolean;
	machine: string | null;
	nameHref: string | null;
	screenHref: string | null;
	pills: ChatPill[];
	slot: ChatSlot | null;
	// The last change of the session (milliseconds), or null: an older bridge sends no time.
	updatedAt: number | null;
};
export type ChatFlags = {
	railEnabled: boolean;
	railHost: string | null;
	allowScreen: boolean;
	allowQuestionAnswer: boolean;
	allowPush: boolean;
	queueEnabled: boolean;
};
export type ChatAge = { seconds: number; text: string; at: string; refreshing: boolean };
export type ChatList = {
	state: 'ok' | 'failed' | 'missing';
	code: string | null;
	failure: string | null;
	age: ChatAge | null;
	refreshFailed: boolean;
};
export type ChatTerminals = {
	host: { name: string; otherHost: { name: string; url: string } | null };
	flags: ChatFlags;
	list: ChatList;
	groups: { space: string | null; rows: ChatRow[] }[];
	machines: { machine: string; rows: ChatRow[] }[];
};

type Obj = Record<string, unknown>;
const fail = (what: string): never => {
	throw new Error(`The inbox answer has no valid ${what}.`);
};
const obj = (value: unknown, what: string): Obj =>
	typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Obj) : fail(what);
const str = (value: unknown, what: string): string => (typeof value === 'string' ? value : fail(what));
const strOrNull = (value: unknown, what: string): string | null => (value === null ? null : str(value, what));
const bool = (value: unknown, what: string): boolean => (typeof value === 'boolean' ? value : fail(what));
const list = (value: unknown, what: string): unknown[] => (Array.isArray(value) ? value : fail(what));
const TONES = ['waiting', 'working', 'idle', 'error'];
const STATES = ['ok', 'failed', 'missing'];

const link = (value: unknown): ChatLink | null => {
	if (value === null) return null;
	const v = obj(value, 'link');
	return { href: str(v.href, 'link'), words: str(v.words, 'link') };
};

function row(value: unknown): ChatRow {
	const v = obj(value, 'row');
	const slot = v.slot === null ? null : obj(v.slot, 'slot');
	return {
		address: str(v.address, 'address'),
		name: str(v.name, 'name'),
		message: str(v.message, 'message'),
		state: str(v.state, 'state'),
		chat: str(v.chat, 'chat'),
		waiting: bool(v.waiting, 'waiting'),
		linked: bool(v.linked, 'linked'),
		machine: strOrNull(v.machine, 'machine'),
		nameHref: strOrNull(v.nameHref, 'nameHref'),
		screenHref: strOrNull(v.screenHref, 'screenHref'),
		pills: list(v.pills, 'pills').map((item) => {
			const p = obj(item, 'pill');
			const tone = str(p.tone, 'pill');
			return TONES.includes(tone) ? { tone: tone as ChatPill['tone'], label: str(p.label, 'pill') } : fail('pill');
		}),
		slot: slot && { peek: bool(slot.peek, 'slot'), badge: str(slot.badge, 'slot'), link: link(slot.link) },
		updatedAt: typeof v.updatedAt === 'number' && Number.isFinite(v.updatedAt) && v.updatedAt > 0 ? v.updatedAt : null
	};
}

export function decodeChatTerminals(input: unknown): ChatTerminals {
	const v = obj(input, 'object');
	const host = obj(v.host, 'host');
	const other = host.otherHost === null ? null : obj(host.otherHost, 'other host');
	const flags = obj(v.flags, 'flags');
	const state = obj(v.list, 'list');
	const age = state.age === null ? null : obj(state.age, 'age');
	const listState = str(state.state, 'list state');
	if (!STATES.includes(listState)) fail('list state');
	return {
		host: { name: str(host.name, 'host'), otherHost: other && { name: str(other.name, 'host'), url: str(other.url, 'host') } },
		flags: {
			railEnabled: bool(flags.railEnabled, 'flags'),
			railHost: strOrNull(flags.railHost, 'flags'),
			allowScreen: bool(flags.allowScreen, 'flags'),
			allowQuestionAnswer: bool(flags.allowQuestionAnswer, 'flags'),
			allowPush: bool(flags.allowPush, 'flags'),
			queueEnabled: bool(flags.queueEnabled, 'flags')
		},
		list: {
			state: listState as ChatList['state'],
			code: strOrNull(state.code, 'code'),
			failure: strOrNull(state.failure, 'failure'),
			age: age && {
				seconds: typeof age.seconds === 'number' && Number.isInteger(age.seconds) ? age.seconds : fail('age'),
				text: str(age.text, 'age'),
				at: str(age.at, 'age'),
				refreshing: bool(age.refreshing, 'age')
			},
			refreshFailed: bool(state.refreshFailed, 'list')
		},
		groups: list(v.groups, 'groups').map((item) => {
			const g = obj(item, 'group');
			return { space: strOrNull(g.space, 'space'), rows: list(g.rows, 'rows').map(row) };
		}),
		machines: list(v.machines, 'machines').map((item) => {
			const m = obj(item, 'machine');
			return { machine: str(m.machine, 'machine'), rows: list(m.rows, 'rows').map(row) };
		})
	};
}

export const getChatTerminals = (options?: RequestOptions) => getJson(TERMINALS_PATH, decodeChatTerminals, options);

// The first read of the page. It waits for the session answer of the layout: a shell whose session read found
// another build (the version rule), no login or no network asks nothing more, so an old shell never reads the inbox of
// a new server. The Link header of the page already started the read (route-reads.json), so the wait costs no round
// trip on a first view.
export async function loadInbox(
	session: Result<Session>,
	options?: RequestOptions
): Promise<Result<ChatTerminals>> {
	if (!session.ok) return { ok: false, error: session.error };
	return getChatTerminals(options);
}
