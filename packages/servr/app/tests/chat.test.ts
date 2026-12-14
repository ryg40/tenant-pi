// The Chatr inbox of the app with no DOM: the answer rules of the cards and the sockets (one answer per tap, no answer
// for a card that no longer matches), the hold of the list reload and of the move to the oldest item, the queue stream
// reconnect, the decoder of the read, and the version rule (an old shell never reads the answer of a new server).
import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { decodeChatTerminals, loadInbox, type ChatRow, type ChatTerminals } from '../src/lib/client/chat.ts';
import { getJson, onVersionMismatch, setAppVersion } from '../src/lib/client/http.ts';
import { sectionLinks } from '../src/lib/client/shell.ts';
import { reloadForVersion, RELOAD_KEY } from '../src/lib/client/version.ts';
import { CardState } from '../src/lib/chat/cards.ts';
import { autoReload, Inbox } from '../src/lib/chat/inbox.ts';
import { createOldestMover, followQueue, RETRY_MS, SEEK_KEY, STARTED_KEY } from '../src/lib/chat/oldest.ts';
import { InboxSockets, type SocketLike } from '../src/lib/chat/sockets.ts';

const QUESTIONS = [
	{ question: 'Which one?', header: 'Pick', options: [{ label: 'Alpha' }, { label: 'Beta', description: 'second' }] }
];

function row(address: string, extra: Partial<ChatRow> = {}): ChatRow {
	return {
		address,
		name: `pane ${address}`,
		message: 'Claude Code · demo',
		state: 'blocked',
		chat: 'record',
		waiting: true,
		linked: false,
		machine: null,
		nameHref: `/chat/t/${address}`,
		screenHref: null,
		pills: [{ tone: 'waiting', label: 'Waiting' }],
		slot: { peek: true, badge: 'Waiting for your answer', link: { href: `/chat/t/${address}`, words: 'Open thread' } },
		...extra
	};
}

function terminals(rows: ChatRow[]): ChatTerminals {
	return {
		host: { name: 'Herdr', otherHost: null },
		flags: { railEnabled: false, railHost: null, allowScreen: true, allowQuestionAnswer: true, allowPush: true, queueEnabled: true },
		list: { state: 'ok', code: null, failure: null, age: { seconds: 1, text: '1 s ago', at: '12:00:00 UTC', refreshing: false }, refreshFailed: false },
		groups: [{ space: 'alpha', rows }],
		machines: []
	};
}

type Line = Record<string, unknown>;
// A bridge session as the socket replays it: hello, the state, the open questions, then session.ready.
const session = (items: { item: string; turn?: number }[], state = 'blocked', kind: string | null = 'question'): Line[] => [
	{ type: 'servr.hello', limits: { command_bytes: 65536 } },
	{ type: 'hello', agent: 'claude-code', can_send: true },
	{ type: 'session.snapshot', session: 'session1', state, kind },
	...items.map(({ item, turn = 1 }) => ({ type: 'question.open', item, turn, questions: QUESTIONS })),
	{ type: 'session.ready' }
];

// A fake WebSocket: plays the lines of `script(url, index)` after it opens, records each sent frame, and answers a
// question.answer with `reply` (the command result of the bridge).
class Bridge {
	sockets: FakeSocket[] = [];
	frames: Line[] = [];
	constructor(
		readonly script: (index: number) => Line[],
		readonly reply: (frame: Line) => Line[] = (frame) => [{ type: 'command.result', id: frame.id, result: 'accepted' }]
	) {}
	open = (url: string): SocketLike => {
		const socket = new FakeSocket(this, url, this.sockets.length);
		this.sockets.push(socket);
		return socket;
	};
	answers = () => this.frames.filter((frame) => frame.type === 'question.answer');
}

class FakeSocket implements SocketLike {
	readyState = 0;
	private readonly listeners: Record<string, ((event: { data: unknown }) => void)[]> = {};
	constructor(
		readonly bridge: Bridge,
		readonly url: string,
		readonly index: number
	) {
		setTimeout(() => {
			this.readyState = 1;
			for (const line of bridge.script(index)) this.emit('message', { data: JSON.stringify(line) });
		}, 0);
	}
	addEventListener(type: string, listener: (event: { data: unknown }) => void): void {
		(this.listeners[type] ??= []).push(listener);
	}
	emit(type: string, event: { data: unknown } = { data: null }): void {
		for (const listener of this.listeners[type] ?? []) listener(event);
	}
	send(data: string): void {
		const frame = JSON.parse(data) as Line;
		this.bridge.frames.push(frame);
		setTimeout(() => {
			for (const line of this.bridge.reply(frame)) this.emit('message', { data: JSON.stringify(line) });
		}, 0);
	}
	close(): void {
		if (this.readyState === 3) return;
		this.readyState = 3;
		setTimeout(() => this.emit('close'), 0);
	}
}

const settle = async (ms = 20) => {
	for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, ms / 5));
};

function inboxWith(bridge: Bridge, rows: ChatRow[], options: { railDraft?: () => boolean } = {}) {
	const sockets = new InboxSockets({ open: bridge.open, url: (address) => `ws://servr.test/chat/ws/${address}`, nextId: () => 'cmd-1' });
	const inbox = new Inbox(terminals(rows), { allowQuestionAnswer: true, live: { sockets, CardState }, ...options });
	return { inbox, sockets };
}

const cardOf = (inbox: Inbox, address: string): CardState => {
	const slot = inbox.slot(address);
	if (slot.kind !== 'card') throw new Error(`no card on ${address}: ${slot.kind}`);
	return slot.card;
};

describe('answers of the inbox cards', () => {
	const withRequest = (method: string, free_text?: boolean) => {
		const lines = session([{ item: 'one' }]);
		if (method === 'hook') lines[1].agent = 'pi';
		lines.splice(-1, 0, {
			type: 'request.open', v: 1, id: 'req1', session: 'session1', method, status: 'pending', kind: 'question',
			...(method === 'hook' ? { item: 'one' } : {}),
			questions: [...QUESTIONS, { ...QUESTIONS[0], multi_select: true }, ...QUESTIONS],
			respond: { decisions: ['accept'], free_text }
		});
		return lines;
	};

	it.each([
		{ agent: 'claude-code', can_send: true, expected: 'question.answer' },
		{ agent: 'pi', can_send: false, expected: 'request.respond' },
		{ agent: 'claude-code', can_send: false, expected: null }
	])('remote $agent with can_send=$can_send sends $expected', async ({ agent, can_send, expected }) => {
		const address = 'fedora/t9';
		const bridge = new Bridge(() => {
			const lines = agent === 'pi' ? withRequest('hook', true) : session([{ item: 'one' }]);
			Object.assign(lines[1], { agent, can_send, read_only_reason: can_send ? null : 'other_machine' });
			return lines;
		});
		const { inbox } = inboxWith(bridge, [row(address, { machine: 'fedora' })]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, address);
		expect(card.interactive).toBe(expected !== null);
		card.list.forEach((_, index) => card.pick(index, 0));
		expect(card.send()).toBe(expected !== null);
		await settle();
		expect(bridge.frames.map((frame) => frame.type)).toEqual(expected ? [expected] : []);
	});

	it.each(['form', 'session', 'no session', 'can_send', 'free_text'])('rechecks a remote answer before Send: %s', async (change) => {
		const revised = 'Which one should we skip?';
		const address = 'fedora/t9';
		const bridge = new Bridge((index) => {
			const peek = index === 0;
			if (change === 'free_text') {
				const lines = withRequest('hook', peek);
				Object.assign(lines[1], { can_send: false, read_only_reason: 'other_machine' });
				return lines;
			}
			const lines = session([{ item: 'one' }]);
			if (!peek && change === 'form') lines[3].questions = [{ ...QUESTIONS[0], question: revised }];
			if (!peek && change === 'session') lines[2].session = 'session2';
			if (change === 'no session') lines[2].session = peek ? null : undefined;
			if (!peek && change === 'can_send') Object.assign(lines[1], { can_send: false, read_only_reason: 'other_machine' });
			return lines;
		});
		const { inbox } = inboxWith(bridge, [row(address, { machine: 'fedora' })]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, address);
		card.list.forEach((_, index) => card.pick(index, 0));
		if (change === 'free_text') card.setText(0, 'draft');
		expect(card.send()).toBe(true);
		if (change === 'no session') {
			await vi.waitFor(() => expect(bridge.frames[0]?.type).toBe('question.answer'));
			return;
		}
		await vi.waitFor(() => {
			const current = cardOf(inbox, address);
			if (change === 'can_send') expect(current.phase).toBe('refused');
			if (change === 'form') expect(current.list[0].question).toBe(revised);
			if (change === 'session') expect(current.isComplete()).toBe(false);
			if (change === 'free_text') expect(current.offersText).toBe(false);
		});
		expect(bridge.frames).toEqual([]);
	});

	it.each(['keys', 'hook'])('offers Other on a %s request and sends text, labels or both', async (method) => {
		const bridge = new Bridge(() => withRequest(method, true));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		expect(card.offersText).toBe(true);
		card.setText(0, 'draft');
		expect(inbox.hasUnsentChoice()).toBe(true);
		card.pick(0, 0);
		card.pick(1, 0);
		card.setText(1, 'also');
		card.setText(2, 'instead');
		card.pick(2, 1);
		for (const bad of ['x'.repeat(2001), 'x\x1b', 'x\ud800', ' \n\t']) {
			card.setText(0, bad);
			expect(card.sendDisabled()).toBe(true);
		}
		const typed = '\t\n' + '\u{10000}'.repeat(1998);
		card.setText(0, typed);
		expect(card.send()).toBe(true);
		await settle();
		expect(bridge.frames[0]).toMatchObject({
			type: 'request.respond', v: 1, request_id: 'req1', session: 'session1', decision: 'accept',
			answers: [
				{ question_index: 0, selected: [], custom_text: typed },
				{ question_index: 1, selected: ['Alpha'], custom_text: 'also' },
				{ question_index: 2, selected: ['Beta'], custom_text: null }
			]
		});
	});

	it('keeps the text offer if Claude Code switches to hook and shows the refusal reason', async () => {
		const bridge = new Bridge((index) => {
			const lines = withRequest('keys', true);
			if (index > 0) {
				const request = lines.find((line) => line.type === 'request.open')!;
				request.method = 'hook';
				request.questions = (request.questions as Line[]).map((q) => Object.fromEntries(Object.entries(q).reverse()));
			}
			return lines;
		}, () => []);
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		card.setText(0, 'first\nsecond');
		card.setText(1, 'also');
		card.pick(2, 1);
		expect(card.send()).toBe(true);
		await vi.waitFor(() => expect(bridge.frames[0]).toBeDefined());
		const sent = bridge.frames[0];
		expect(sent).toMatchObject({ type: 'request.respond', answers: [
			{ custom_text: 'first\nsecond' }, { custom_text: 'also' }, { selected: ['Beta'] }
		] });
		const feed = (line: Line) => bridge.sockets.at(-1)!.emit('message', { data: JSON.stringify(line) });
		const next = withRequest('keys', true);
		Object.assign(next.find((line) => line.type === 'request.open')!, { id: 'next', session: 'new' });
		feed({ type: 'session.changed' });
		next.forEach(feed);
		cardOf(inbox, 't3').setText(0, 'new draft');
		next.forEach(feed);
		feed({ type: 'command.result', id: sent.id, result: 'refused', reason: 'line-break-marker' });
		expect(card.status).toContain('line-break-marker');
		await vi.waitFor(() => expect(inbox.view(row('t3')).notices.some((notice) => notice.words.includes('line-break-marker'))).toBe(true));
		expect(cardOf(inbox, 't3').typed[0]).toBe('new draft');
	});

	it.each([false, undefined])('keeps the ordinary Claude Code card when free_text is %s', async (flag) => {
		const bridge = new Bridge(() => withRequest('keys', flag));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		expect(card.offersText).toBe(false);
		card.pick(0, 0);
		card.send();
		await settle();
		expect(bridge.frames[0]).toMatchObject({ type: 'question.answer', item: 'one' });
		expect(bridge.frames[0].answers).toEqual([{ question_index: 0, selected: ['Alpha'] }]);
	});

	it('does not send a draft after the bridge withdraws the offer on the answer socket', async () => {
		const bridge = new Bridge((index) => withRequest('keys', index === 0));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		card.setText(0, 'draft');
		card.setText(1, 'second');
		card.pick(2, 0);
		expect(card.send()).toBe(true);
		await settle();
		expect(bridge.frames).toEqual([]);
		expect(cardOf(inbox, 't3').offersText).toBe(false);
	});

	it('one tap on Send sends one question.answer, and a second tap sends nothing', async () => {
		const bridge = new Bridge(() => session([{ item: 'item-1' }]));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		expect(card.interactive).toBe(true);
		expect(card.sendDisabled()).toBe(true);
		card.pick(0, 1);
		expect(card.send()).toBe(true);
		expect(card.send()).toBe(false);
		expect(card.phase).toBe('sending');
		await settle(60);
		expect(bridge.answers()).toEqual([
			{ type: 'question.answer', id: 'cmd-1', item: 'item-1', answers: [{ question_index: 0, selected: ['Beta'] }] }
		]);
		expect(card.phase).toBe('accepted');
		expect(inbox.sendsInFlight).toBe(1);
	});

	it('sends nothing when the open question is no longer the one of the card, and draws the new question', async () => {
		// The peek sees item-1; when the owner sends, the pane asks item-2.
		const bridge = new Bridge((index) => session([{ item: index === 0 ? 'item-1' : 'item-2' }]));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		card.pick(0, 0);
		card.send();
		await settle(60);
		expect(bridge.answers()).toEqual([]);
		expect(cardOf(inbox, 't3')).not.toBe(card);
		expect(cardOf(inbox, 't3').item).toBe('item-2');
	});

	it('sends nothing for a pane that is no longer blocked, and shows its new state', async () => {
		const bridge = new Bridge((index) => (index === 0 ? session([{ item: 'item-1' }]) : session([], 'working', null)));
		const { inbox } = inboxWith(bridge, [row('t3')]);
		await inbox.hydrateAll();
		cardOf(inbox, 't3').pick(0, 0);
		cardOf(inbox, 't3').send();
		await settle(60);
		expect(bridge.answers()).toEqual([]);
		const view = inbox.view(inbox.rows()[0]);
		expect([view.state, view.waiting, view.slot.kind, view.pills]).toEqual(['working', false, 'none', [{ tone: 'working', label: 'Working' }]]);
	});

	it('keeps a Pi question read-only and sends no answer from the public origin', async () => {
		const pi = new Bridge(() => session([{ item: 'item-1' }]).map((line) => (line.type === 'hello' ? { ...line, agent: 'pi' } : line)));
		const { inbox } = inboxWith(pi, [row('t3')]);
		await inbox.hydrateAll();
		const card = cardOf(inbox, 't3');
		expect([card.interactive, card.readOnlyNote]).toEqual([false, 'Read-only on the phone: answer this Pi question on the desktop.']);
		card.pick(0, 0);
		expect(card.send()).toBe(false);

		const bridge = new Bridge(() => session([{ item: 'item-1' }]));
		const sockets = new InboxSockets({ open: bridge.open, url: (address) => address });
		const publicInbox = new Inbox(terminals([row('t3')]), { allowQuestionAnswer: false, live: { sockets, CardState } });
		await publicInbox.hydrateAll();
		expect(cardOf(publicInbox, 't3').interactive).toBe(false);
		expect(cardOf(publicInbox, 't3').send()).toBe(false);
		expect(bridge.answers()).toEqual([]);
	});

	it('runs one socket at a time, and a peek that fails shows the plain thread link', async () => {
		const bridge = new Bridge((index) => (index < 2 ? [{ type: 'exit' }] : session([{ item: 'item-2' }])));
		const { inbox } = inboxWith(bridge, [row('t3'), row('t4')]);
		vi.useFakeTimers();
		const done = inbox.hydrateAll();
		await vi.runAllTimersAsync();
		await done;
		vi.useRealTimers();
		expect(inbox.slot('t3')).toEqual({ kind: 'plain', href: '/chat/t/t3' });
		expect(inbox.slot('t4').kind).toBe('card');
		expect(bridge.sockets.map((socket) => socket.url.split('/').pop())).toEqual(['t3', 't3', 't4']);
	});
});

describe('the hold of the reload and of the move', () => {
	it('keeps an unsent pick through a reload of the list, and peeks the other rows again', async () => {
		const bridge = new Bridge(() => session([{ item: 'item-1' }]));
		const { inbox } = inboxWith(bridge, [row('t3'), row('t4')]);
		await inbox.hydrateAll();
		const held = cardOf(inbox, 't3');
		held.pick(0, 1);
		expect(inbox.hasUnsentChoice()).toBe(true);
		inbox.replace(terminals([row('t3'), row('t4'), row('t5')]));
		expect(cardOf(inbox, 't3')).toBe(held);
		expect(held.isPicked(0, 1)).toBe(true);
		expect(inbox.slot('t4').kind).toBe('fallback');
		expect(inbox.pending().map((pending) => pending.address)).toEqual(['t4', 't5']);
	});

	it('holds an automatic reload while a pick, a send or a typed owner-row draft waits, and runs it once after', () => {
		let draft = true;
		const runs: boolean[] = [];
		const reload = autoReload(() => draft, (seek) => runs.push(seek));
		reload.request(true);
		reload.request();
		expect([runs, reload.pending()]).toEqual([[], true]);
		reload.retry();
		expect(runs).toEqual([]);
		draft = false;
		reload.retry();
		reload.retry();
		expect([runs, reload.pending()]).toEqual([[true], false]);

		const bridge = new Bridge(() => session([]));
		const { inbox } = inboxWith(bridge, [row('t3')], { railDraft: () => draft });
		draft = true;
		expect(inbox.hasUnsentChoice()).toBe(true);
	});

	it('does not move to the oldest item while a draft or a send is in flight', () => {
		const store = new Map<string, string>();
		const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
		let held = true;
		let busy = false;
		const moves: string[] = [];
		const shown: (string | null)[] = [];
		const mover = createOldestMover({
			inbox: true,
			held: () => held,
			busy: () => busy,
			go: (href) => moves.push(href),
			show: (item) => shown.push(item ? item.key : null),
			storage
		});
		expect(store.get(STARTED_KEY)).toBe('1');
		mover.update({ v: 1, items: [{ type: 'pane', key: 'k1', since: 1, href: '/chat/t/t9', address: 't9' }] });
		expect([moves, shown]).toEqual([[], ['k1']]);
		// A send in flight: a tap on the line still waits.
		held = false;
		busy = true;
		mover.tap();
		expect(moves).toEqual([]);
		busy = false;
		mover.check();
		expect(moves).toEqual(['/chat/t/t9']);
		expect(store.has(SEEK_KEY)).toBe(true);
	});

	it('gives the queue again after a refused stream, and the cards keep their picks', async () => {
		vi.useFakeTimers();
		const sources: { readyState: number; emit: (type: string, data?: unknown) => void; closed: boolean }[] = [];
		const open = () => {
			const listeners: Record<string, ((event: { data: unknown }) => void)[]> = {};
			const source = {
				readyState: 1,
				closed: false,
				close() {
					this.closed = true;
				},
				addEventListener(type: string, listener: (event: { data: unknown }) => void) {
					(listeners[type] ??= []).push(listener);
				},
				emit(type: string, data?: unknown) {
					for (const listener of listeners[type] ?? []) listener({ data });
				}
			};
			sources.push(source);
			return source;
		};
		const updates: unknown[] = [];
		const mover = { update: (payload: unknown) => updates.push(payload), pause: () => updates.push('pause') } as unknown as Parameters<typeof followQueue>[0];
		const card = new CardState(QUESTIONS, { item: 'item-1', agent: 'claude-code', canSend: true, onSend: () => {} });
		card.pick(0, 0);
		const queue = followQueue(mover, open, () => false);
		queue.start();
		sources[0].emit('message', JSON.stringify({ v: 1, items: [] }));
		sources[0].readyState = 2;
		sources[0].emit('error');
		expect(sources[0].closed).toBe(true);
		await vi.advanceTimersByTimeAsync(RETRY_MS);
		sources[1].emit('message', JSON.stringify({ v: 1, items: [] }));
		vi.useRealTimers();
		expect(updates).toEqual([{ v: 1, items: [] }, 'pause', { v: 1, items: [] }]);
		expect([card.holdsChoice(), card.isPicked(0, 0)]).toEqual([true, true]);
	});
});

describe('the read of the inbox and the version rule', () => {
	afterEach(() => {
		setAppVersion('');
		onVersionMismatch(null);
	});

	it('decodes the read, and refuses an answer of another shape', () => {
		const data = terminals([row('t3'), row('t5', { slot: null, waiting: false, state: 'idle', pills: [{ tone: 'idle', label: 'Idle' }] })]);
		expect(decodeChatTerminals(JSON.parse(JSON.stringify(data)))).toEqual(data);
		expect(() => decodeChatTerminals({ ...data, groups: [{ space: 'a', rows: [{ address: 't1' }] }] })).toThrow();
		expect(() => decodeChatTerminals({ ...data, list: { ...data.list, state: 'gone' } })).toThrow();
	});

	it('an old shell never reads the answer of a new server, and reloads once for each server version', async () => {
		setAppVersion('build-1');
		const mismatches: string[] = [];
		onVersionMismatch((version) => mismatches.push(version));
		const decode = vi.fn((input: unknown) => input);
		const fetchImpl = vi.fn(async () =>
			new Response(JSON.stringify({ schema: 2, threads: [] }), { status: 200, headers: { 'x-servr-app-version': 'build-2' } })
		);
		const result = await getJson('/api/v1/chat/terminals', decode, { fetchImpl, delays: [] });
		expect(result.ok ? 'read' : result.error.kind).toBe('version');
		expect(decode).not.toHaveBeenCalled();
		expect(mismatches).toEqual(['build-2']);

		// The read of the inbox waits for the session: a session read that found another build asks nothing more.
		const fetchMore = vi.fn(async () => new Response('{}', { status: 200 }));
		const inbox = await loadInbox(result as never, { fetchImpl: fetchMore, delays: [] });
		expect([inbox.ok, fetchMore.mock.calls.length]).toEqual([false, 0]);

		const store = new Map<string, string>();
		const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) };
		const reload = vi.fn();
		expect(await reloadForVersion('build-2', { storage, worker: null, reload })).toBe(true);
		expect(await reloadForVersion('build-2', { storage, worker: null, reload })).toBe(false);
		expect([reload.mock.calls.length, store.get(RELOAD_KEY)]).toEqual([1, 'build-2']);
	});

	it('reads an answer of the same build, and the answer of a write as before', async () => {
		setAppVersion('build-1');
		const fetchImpl = async () => new Response('{"ok":1}', { status: 200, headers: { 'x-servr-app-version': 'build-1' } });
		const result = await getJson('/api/v1/session', (input) => input, { fetchImpl, delays: [] });
		expect(result).toEqual({ ok: true, value: { ok: 1 } });
	});
});

describe('section links of Chatr', () => {
	it('loads Chatr in full from the other sections, and the other sections in full from Chatr', () => {
		const fromTravelr = sectionLinks(['travelr', 'chat'], '/travelr');
		expect(fromTravelr.find((link) => link.id === 'chat')?.soft).toBe(false);
		expect(fromTravelr.find((link) => link.id === 'travelr')?.soft).toBe(true);
		const fromChat = sectionLinks(['travelr', 'chat'], '/chat');
		expect(fromChat.find((link) => link.id === 'travelr')?.soft).toBe(false);
		expect(fromChat.find((link) => link.id === 'chat')).toMatchObject({ soft: true, current: true });
	});
});

describe('Chatr service worker push cap', () => {
	it('closes the oldest open notifications at the cap and closes nothing when replacing the same tag', async () => {
		const swSource = readFileSync(new URL('../src/service-worker.ts', import.meta.url), 'utf8');
		const maxOpenMatch = swSource.match(/const MAX_OPEN = (\d+);/);
		expect(maxOpenMatch).not.toBeNull();
		const maxOpen = Number(maxOpenMatch![1]);
		expect(maxOpen).toBeGreaterThan(0);

		const handlers: Record<string, (event: unknown) => void> = {};
		let open: { tag: string; timestamp: number; close: () => void }[] = [];
		const closed: string[] = [];
		const shown: { title: string; options: unknown }[] = [];
		const fakeSelf = {
			location: { origin: 'http://servr.test' },
			addEventListener: (type: string, handler: (event: unknown) => void) => {
				handlers[type] = handler;
			},
			skipWaiting: async () => {},
			clients: { claim: async () => {}, matchAll: async () => [], openWindow: async () => {} },
			registration: {
				getNotifications: async () => open,
				showNotification: async (title: string, options: unknown) => {
					shown.push({ title, options });
				}
			}
		};
		vi.resetModules();
		vi.doMock('$app/env', () => ({ version: 'test' }));
		vi.doMock('$app/service-worker', () => ({ self: fakeSelf }));
		await import('../src/service-worker.ts');

		const tagFor = (i: number) => `pane:${String(i).padStart(2, '0')}`;
		const oldest = (count: number) => Array.from({ length: count }, (_, i) => tagFor(i));

		const push = async (count: number, payload: { title: string; body: string; tag: string }) => {
			closed.length = 0;
			shown.length = 0;
			open = Array.from({ length: count }, (_, i) => {
				const tag = tagFor(i);
				return { tag, timestamp: 1000 + i * 100, close: () => void closed.push(tag) };
			}).reverse();
			let done: Promise<unknown> | undefined;
			handlers.push({
				data: { json: () => payload },
				waitUntil: (promise: Promise<unknown>) => {
					done = promise;
				}
			});
			await done;
		};

		await push(maxOpen, { title: 'Herdr', body: 'worker-1: permission', tag: 'pane:new' });
		expect(closed).toEqual(oldest(1));
		expect(shown).toEqual([{ title: 'Herdr', options: { body: 'worker-1: permission', tag: 'pane:new', renotify: true } }]);

		await push(maxOpen + 2, { title: 'Herdr', body: 'worker-2: question', tag: 'pane:new' });
		expect(closed).toEqual(oldest(3));
		expect(shown).toHaveLength(1);

		const existingTag = tagFor(Math.floor(maxOpen / 2));
		await push(maxOpen, { title: 'Herdr', body: 'worker-1: auth', tag: existingTag });
		expect(closed).toEqual([]);
		expect(shown).toEqual([{ title: 'Herdr', options: { body: 'worker-1: auth', tag: existingTag, renotify: true } }]);
	});
});
