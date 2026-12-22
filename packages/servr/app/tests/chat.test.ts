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
import { Thread } from '../src/lib/chat/thread.ts';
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
		updatedAt: null,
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

describe('the in-page thread', () => {
	const threadOf = (bridge: Bridge, address = 't3', allowed = true) =>
		new Thread(address, { open: bridge.open, allowAnswers: () => allowed, changed: () => {} });
	const feed = (socket: FakeSocket, line: Line) => socket.emit('message', { data: JSON.stringify(line) });

	it('rejects a late grant after a pane change and never opens a screen-only pane', async () => {
		const bridge = new Bridge(() => session([{ item: 'question' }]), () => []);
		const screen = row('t5', { chat: 'none', nameHref: '/chat/s/t5', screenHref: '/chat/s/t5' });
		const rows = [row('t3'), row('t4'), screen];
		const { inbox } = inboxWith(bridge, rows);
		const old = threadOf(bridge);
		const current = threadOf(bridge, 't4', false);
		inbox.select('t3');
		old.connect();
		await settle();
		const stale = old.cards[0];
		const version = inbox.version;
		inbox.report('t3', 'working', '');
		old.disconnect();
		inbox.select('t4');
		current.connect();
		await settle();
		inbox.replace(terminals(rows), version);
		feed(bridge.sockets[0], { type: 'hello', can_send: true });
		feed(bridge.sockets[0], { type: 'session.state', state: 'blocked' });
		stale.pick(0, 0);
		expect(stale.send()).toBe(false);
		expect(current.cards[0].interactive).toBe(false);
		expect(inbox.view(rows[0]).waiting).toBe(false);
		expect(inbox.select(screen.address)).toBe(false);
		expect(inbox.selected).toBe('t4');
		expect(inbox.pending()).not.toContain(screen);
		expect(bridge.frames).toEqual([]);
		const previous = bridge.sockets.at(-1)!;
		current.connect();
		await settle();
		feed(bridge.sockets.at(-1)!, { type: 'hello', agent: 'claude-code', can_send: false });
		feed(previous, { type: 'hello', agent: 'claude-code', can_send: true });
		expect(current.ready).toBe(true);
		expect(current.writable).toBe(false);
		current.disconnect();
	});

	const hook = { type: 'request.open', v: 1, id: 'choice', session: 'session1', kind: 'question', item: 'one',
		method: 'hook', status: 'pending', questions: QUESTIONS, respond: { decisions: ['accept'], free_text: true } };
	const label = { type: 'question.open', item: hook.item, turn: 1, questions: QUESTIONS };
	const snapshot = { type: 'session.snapshot', session: hook.session, state: 'blocked', kind: 'question' };
	const ready = { type: 'session.ready', session: hook.session };
	const answer = (card: CardState, pick: number) => {
		card.pick(0, pick);
		card.send();
	};
	const uncertain = (frame: Line) => [{ type: 'command.result', id: frame.id, result: 'unconfirmed' }];

	// One pane in both views of a page. Each socket plays `lines()`.
	async function bothViews(lines: () => Line[], reply?: (frame: Line) => Line[]) {
		const bridge = new Bridge(() => [{ type: 'hello', agent: 'claude-code', can_send: true }, snapshot, ...lines(), ready], reply);
		const sentRequests = new Set<string>();
		const thread = new Thread('t3', { open: bridge.open, allowAnswers: () => true, changed: () => {}, sentRequests });
		const sockets = new InboxSockets({ open: bridge.open, url: (address) => address, sentRequests });
		const inbox = new Inbox(terminals([row('t3')]), {
			allowQuestionAnswer: true, live: { sockets, CardState }, threads: new Map([['t3', thread]])
		});
		inbox.subscribe(() => thread.syncCards());
		thread.connect();
		await settle();
		return { bridge, thread, inbox };
	}

	it('keeps the answer across reconnect but never repeats an accepted request after removal and replay', async () => {
		const bridge = new Bridge(() => [
			{ type: 'hello', agent: 'pi', can_send: false, read_only_reason: 'other_machine' },
			snapshot, label, hook, ready
		]);
		const thread = threadOf(bridge, 'remote/t3');
		thread.connect();
		await settle();
		const card = thread.cards[0];
		card.setText(0, 'kept');
		thread.disconnect();
		expect(thread.held).toBe(true);
		thread.connect();
		await settle();
		const socket = bridge.sockets.at(-1)!;
		feed(socket, { ...hook, method: 'terminal' });
		expect(card.send()).toBe(false);
		expect(thread.cards[0].interactive).toBe(false);
		feed(socket, hook);
		thread.cards[0].send();
		const sent = bridge.frames[0];
		expect(sent).toMatchObject({ type: 'request.respond', request_id: hook.id, answers: [{ custom_text: 'kept' }] });
		feed(socket, { type: 'command.result', id: sent.id, result: 'accepted' });
		feed(socket, { type: 'request.closed', id: hook.id });
		thread.connect();
		await settle();
		thread.cards[0].setText(0, 'do not repeat');
		thread.cards[0].send();
		expect(bridge.frames).toEqual([sent]);
		thread.disconnect();
	});

	it('never sends the hook of a question whose label answer has no sure result', async () => {
		let lines: Line[] = [label];
		const { bridge, thread, inbox } = await bothViews(() => lines, uncertain);
		answer(thread.cards[0], 0);
		feed(bridge.sockets[0], hook);
		answer(thread.cards[0], 1);
		await settle();
		answer(thread.cards[0], 1);
		thread.disconnect();
		lines = [label, hook];
		await inbox.hydrateAll();
		answer(cardOf(inbox, 't3'), 1);
		await settle();
		expect(bridge.frames).toMatchObject([{ type: 'question.answer', item: hook.item }]);
	});

	it('answers a call one time when its session file is replaced, and leaves another call open', async () => {
		const at = (turn: number) => [{ ...label, turn }, hook];
		let lines: Line[] = at(2);
		const { bridge, thread, inbox } = await bothViews(() => lines, uncertain);
		const reconnect = async (next: Line[]) => {
			lines = next;
			thread.connect();
			await settle();
		};
		thread.cards[0].setText(0, 'kept');
		await reconnect(at(1));
		thread.cards[0].send();
		await settle();
		await reconnect(at(3));
		thread.cards.forEach((card) => answer(card, 1));
		await inbox.hydrateAll();
		answer(cardOf(inbox, 't3'), 1);
		await settle();
		expect(bridge.frames).toMatchObject([{ type: 'request.respond', request_id: hook.id, answers: [{ custom_text: 'kept' }] }]);

		const answered = { type: 'question.answered', turn: label.turn, item: label.item, state: 'answered', answers: [
			{ question_index: 0, question: QUESTIONS[0].question, kind: 'option', selected: ['Alpha'], custom_text: null, notes: null }] };
		await reconnect([label, answered, { ...label, item: 'two' }]);
		inbox.replace(terminals([row('t3')]));
		await inbox.hydrateAll();
		expect(cardOf(inbox, 't3').interactive).toBe(true);
		answer(thread.cards[0], 1);
		expect(bridge.frames[1]).toMatchObject({ type: 'question.answer', item: 'two' });
		thread.disconnect();
	});

	it('keeps typed texts in view after the terminal ends and leaves the list, until Dismiss', async () => {
		const { bridge, thread, inbox } = await bothViews(() => [label, hook]);
		thread.cards[0].setText(0, 'answer');
		thread.edit('message');
		feed(bridge.sockets[0], { type: 'request.closed', v: 1, id: hook.id, session: hook.session, kind: 'question', reason: 'terminal_ended' });
		feed(bridge.sockets[0], { type: 'exit', reason: 'terminal_ended' });
		expect(thread.problem).not.toBe('');
		expect(thread.unsent.map(({ words }) => words).sort()).toEqual(['answer', 'message']);
		inbox.replace(terminals([]));
		const left = () => inbox.missing.flatMap(({ unsent }) => unsent);
		for (const words of ['message', 'answer']) {
			expect(left().map((text) => text.words)).toContain(words);
			expect(inbox.hasUnsentChoice()).toBe(true);
			left().find((text) => text.words === words)!.forget();
		}
		expect(left()).toEqual([]);
		expect(inbox.hasUnsentChoice()).toBe(false);
	});

	it('shows a typed answer as unsent when its request goes away, and gives it back with the request', async () => {
		let lines: Line[] = [label, hook];
		const { bridge, thread, inbox } = await bothViews(() => lines);
		const socket = bridge.sockets[0];
		thread.cards[0].setText(0, 'kept');
		feed(socket, { type: 'request.closed', v: 1, id: hook.id, session: hook.session, kind: 'question', reason: 'superseded' });
		expect(thread.unsent.map((text) => text.words)).toEqual(['kept']);
		feed(socket, hook);
		expect(thread.unsent).toEqual([]);
		expect(thread.cards[0].typed).toEqual(['kept']);
		thread.disconnect();

		await inbox.hydrateAll();
		cardOf(inbox, 't3').setText(0, 'inline');
		lines = [label];
		cardOf(inbox, 't3').send();
		await settle();
		expect(cardOf(inbox, 't3').offersText).toBe(false);
		const { unsent } = inbox.view(row('t3'));
		expect(unsent.map(({ words }) => words).sort()).toEqual(['inline', 'kept']);
		unsent.forEach(({ forget }) => forget());
		expect(inbox.view(row('t3')).unsent).toEqual([]);
		expect(thread.held).toBe(false);
		expect(bridge.frames).toEqual([]);
	});

	it('sends the thread answer after the bridge refuses the inbox answer that was on its way', async () => {
		const { bridge, thread, inbox } = await bothViews(() => [label, hook], () => []);
		await inbox.hydrateAll();
		answer(cardOf(inbox, 't3'), 0);
		await settle();
		thread.cards[0].setText(0, 'mine');
		thread.cards[0].send();
		feed(bridge.sockets.at(-1)!, { type: 'command.result', id: bridge.frames[0].id, result: 'refused' });
		await settle();
		thread.cards[0].send();
		expect(bridge.frames).toMatchObject([
			{ type: 'request.respond', request_id: hook.id, answers: [{ selected: ['Alpha'] }] },
			{ type: 'request.respond', request_id: hook.id, answers: [{ custom_text: 'mine' }] }
		]);
		thread.disconnect();
	});

	it('keeps a dismissed text away after the bridge refuses the inbox answer, and keeps the lock until then', async () => {
		const { bridge, thread, inbox } = await bothViews(() => [label, hook], () => []);
		await inbox.hydrateAll();
		answer(cardOf(inbox, 't3'), 0);
		await settle();
		thread.cards[0].setText(0, 'mine');
		// A refresh while the inbox answer waits: the thread card is locked, and the text waits beside it.
		thread.syncCards();
		expect(thread.cards[0].interactive).toBe(false);
		thread.unsent.find((text) => text.words === 'mine')!.forget();
		thread.syncCards();
		expect(thread.unsent).toEqual([]);
		expect(thread.cards[0].interactive).toBe(false);
		feed(bridge.sockets.at(-1)!, { type: 'command.result', id: bridge.frames[0].id, result: 'refused' });
		await settle();
		expect(thread.cards[0].interactive).toBe(true);
		expect(thread.cards[0].typed).toEqual(['']);
		expect(thread.unsent).toEqual([]);
		answer(thread.cards[0], 1);
		expect(bridge.frames).toMatchObject([
			{ type: 'request.respond', request_id: hook.id, answers: [{ selected: ['Alpha'] }] },
			{ type: 'request.respond', request_id: hook.id, answers: [{ selected: ['Beta'], custom_text: null }] }
		]);
		thread.disconnect();
	});

	it('names the session of each text of an earlier session, and the new session fills its fields only with its own', async () => {
		const { bridge, thread } = await bothViews(() => [label, hook]);
		thread.cards[0].setText(0, 'answer');
		thread.edit('message');
		const socket = bridge.sockets[0];
		feed(socket, { type: 'session.changed' });
		feed(socket, { type: 'session.snapshot', session: 'session2', state: 'blocked', kind: 'question' });
		feed(socket, label);
		feed(socket, { ...hook, session: 'session2' });
		feed(socket, { type: 'session.ready', session: 'session2' });
		expect(thread.draft).toBe('');
		expect(thread.cards[0].typed).toEqual(['']);
		expect(thread.unsent.map(({ words }) => words).sort()).toEqual(['answer', 'message']);
		// Each label tells the earlier session from the new one by a start of its ID (unsentLabel), of any length.
		const told = (words: string) => [...hook.session].some((_, end) => {
			const start = hook.session.slice(0, end + 1);
			return words.includes(start) && !'session2'.startsWith(start);
		});
		expect(thread.unsent.every(({ label }) => told(label))).toBe(true);
		expect(thread.held).toBe(true);
		for (const text of thread.unsent) text.forget();
		expect(thread.held).toBe(false);
		thread.disconnect();
	});

	it('shows a waiting screen on the same page and restores the inactive session draft', async () => {
		const bridge = new Bridge(() => session([], 'idle', null));
		const thread = threadOf(bridge);
		const screen = row('t5', { chat: 'none', nameHref: '/chat/s/t5', screenHref: '/chat/s/t5', slot: null });
		const inbox = new Inbox(terminals([row('t3'), screen]), {
			allowQuestionAnswer: true, threadDraft: () => thread.held
		});
		inbox.select('t3');
		thread.connect();
		await settle();
		thread.edit('inactive draft');
		const socket = bridge.sockets[0];
		feed(socket, { type: 'session.changed' });
		feed(socket, { type: 'session.snapshot', session: 'session2', state: 'idle' });
		feed(socket, { type: 'session.ready', session: 'session2' });

		let page = '/chat';
		let visible: ChatRow | undefined;
		const mover = createOldestMover({
			inbox: true, storage: null, held: () => inbox.hasUnsentChoice(),
			go: (href) => { page = href; },
			openHere: (item) => {
				if (item.type !== 'pane') return;
				inbox.showWaiting(item, inbox.hasUnsentChoice(), (row) => inbox.select(row.address), (row) => {
					thread.disconnect();
					inbox.select('');
					visible = row;
				});
			}
		});
		mover.update({ v: 1, items: [{ type: 'pane', address: screen.address, key: 'fresh', since: 1, href: screen.screenHref }] });
		expect(thread.unsent.map(({ words }) => words)).toEqual(['inactive draft']);
		expect(visible).toBeUndefined();
		mover.tap();
		expect(page).toBe('/chat');
		expect(visible?.screenHref).toBe(screen.screenHref);
		inbox.select('t3');
		thread.connect();
		await settle();
		expect(thread.draft).toBe('inactive draft');
		thread.disconnect();
	});

	it('restores an unsent answer only when the same session and form return', async () => {
		const bridge = new Bridge(() => session([]));
		const thread = threadOf(bridge);
		thread.connect();
		await settle();
		const socket = bridge.sockets[0];
		const show = (session: string) => {
			feed(socket, { type: 'session.changed' });
			feed(socket, { type: 'session.snapshot', session, state: 'blocked' });
			feed(socket, { ...hook, session });
			feed(socket, { type: 'session.ready', session });
		};
		feed(socket, hook);
		thread.cards[0].setText(0, 'unsent');
		show('session2');
		thread.cards[0].send();
		show('session1');
		thread.cards[0].send();
		expect(bridge.frames).toMatchObject([{ type: 'request.respond', session: 'session1', answers: [{ custom_text: 'unsent' }] }]);
		thread.disconnect();
	});

	it('allows a writable remote Pi hook but not a Pi question that is only in the terminal', async () => {
		const bridge = new Bridge(() => [
			{ type: 'hello', agent: 'pi', can_send: true, read_only_reason: null },
			snapshot, label, { ...hook, method: 'terminal' }, ready
		]);
		const thread = threadOf(bridge, 'remote/t3');
		thread.connect();
		await settle();
		thread.cards[0].pick(0, 0);
		thread.cards[0].send();
		expect(bridge.frames).toEqual([]);
		feed(bridge.sockets[0], hook);
		thread.cards[0].pick(0, 1);
		thread.cards[0].send();
		expect(bridge.frames).toMatchObject([{ type: 'request.respond', request_id: hook.id, answers: [{ selected: ['Beta'] }] }]);
		thread.disconnect();
	});

	it('shows a refusal or lost receipt only with the original session on return', async () => {
		for (const result of ['refused', 'uncertain']) {
			const bridge = new Bridge(() => session([], 'idle'), () => []);
			const thread = threadOf(bridge);
			thread.connect();
			await settle();
			const socket = bridge.sockets[0];
			thread.edit('original');
			thread.prompt();
			feed(socket, { type: 'session.changed' });
			feed(socket, { type: 'session.snapshot', session: 'session2' });
			feed(socket, { type: 'session.ready', session: 'session2' });
			if (result === 'refused') feed(socket, { type: 'command.result', id: bridge.frames[0].id, result });
			else socket.emit('close');
			expect(thread.receipt).toBeUndefined();
			thread.connect();
			await settle();
			expect(thread.draft).toBe('original');
			expect(thread.receipt?.result).toBe(result);
			thread.disconnect();
		}
	});

	it('clears only a matching accepted draft and never replays a lost command', async () => {
		const bridge = new Bridge(() => session([], 'idle'), () => []);
		const thread = threadOf(bridge);
		thread.connect();
		await settle();
		thread.edit('first');
		thread.prompt();
		thread.prompt();
		const socket = bridge.sockets[0];
		const result = (id: unknown, result: string) => feed(socket, { type: 'command.result', id, result });
		result('wrong', 'accepted');
		expect(thread.draft).toBe('first');
		result(bridge.frames[0].id, 'refused');
		expect(thread.draft).toBe('first');
		thread.prompt();
		result(bridge.frames[1].id, 'accepted');
		expect(thread.draft).toBe('');
		thread.edit('second');
		thread.prompt();
		thread.disconnect();
		expect(thread.receipt?.result).toBe('uncertain');
		thread.connect();
		await settle();
		result(bridge.frames[2].id, 'accepted');
		expect(thread.draft).toBe('second');
		expect(bridge.frames.map(({ text }) => text)).toEqual(['first', 'first', 'second']);
		const live = bridge.sockets.at(-1)!;
		feed(live, { type: 'session.state', state: 'working' });
		thread.stop();
		const stop = bridge.frames.at(-1)!;
		expect(stop.type).toBe('turn.stop');
		feed(live, { type: 'command.result', id: stop.id, result: 'accepted' });
		expect(thread.draft).toBe('second');

		feed(live, { type: 'session.changed' });
		feed(live, { type: 'session.snapshot', session: 'session2' });
		feed(live, { type: 'session.ready', session: 'session2' });
		expect(thread.draft).toBe('');
		thread.edit('another session');
		feed(live, { type: 'session.changed' });
		feed(live, { type: 'session.snapshot', session: 'session1' });
		expect(thread.draft).toBe('');
		feed(live, { type: 'session.ready', session: 'session1' });
		expect(thread.draft).toBe('second');
		thread.disconnect();
	});

	it('refuses a truncated or expired permission and never repeats a decision', async () => {
		const bridge = new Bridge(() => session([], 'blocked', 'permission'), () => []);
		const thread = threadOf(bridge);
		thread.connect();
		await settle();
		const socket = bridge.sockets[0];
		const offer = { type: 'request.open', v: 1, id: 'permission', session: 'session1', kind: 'permission',
			method: 'hook', status: 'pending', tool: 'Read', arg: 'notes', arg_truncated: false,
			respond: { decisions: ['accept', 'decline'] } };
		feed(socket, { ...offer, arg_truncated: true });
		thread.decide(thread.requests[0], 'accept');
		feed(socket, { ...offer, expires_at: '2020-01-01T00:00:00Z' });
		thread.decide(thread.requests[0], 'accept');
		expect(bridge.frames).toEqual([]);
		feed(socket, offer);
		thread.decide(thread.requests[0], 'accept');
		const sent = bridge.frames[0];
		expect(sent).toMatchObject({ type: 'request.respond', request_id: offer.id, decision: 'accept' });
		feed(socket, { type: 'command.result', id: sent.id, result: 'accepted' });
		thread.decide(thread.requests[0], 'decline');
		expect(bridge.frames).toEqual([sent]);
		thread.disconnect();
	});

	it('gives the decision back after a refusal with its reason, but never after an uncertain result', async () => {
		const bridge = new Bridge(() => session([], 'blocked', 'permission'), () => []);
		const thread = threadOf(bridge);
		thread.connect();
		await settle();
		const socket = bridge.sockets[0];
		feed(socket, { type: 'request.open', v: 1, id: 'permission', session: 'session1', kind: 'permission',
			method: 'hook', status: 'pending', tool: 'Read', arg: 'notes', arg_truncated: false,
			respond: { decisions: ['accept', 'decline'] } });
		const request = () => thread.requests[0];
		thread.decide(request(), 'accept');
		expect(thread.canDecide(request())).toBe(false);
		feed(socket, { type: 'command.result', id: bridge.frames[0].id, result: 'refused', reason: 'stale' });
		expect(thread.canDecide(request())).toBe(true);
		expect(thread.refusal(request())).toBe('stale');
		expect(thread.status).toBe('');
		thread.decide(request(), 'decline');
		expect(thread.refusal(request())).toBe('');
		feed(socket, { type: 'command.result', id: bridge.frames[1].id, result: 'unconfirmed' });
		expect(thread.canDecide(request())).toBe(false);
		thread.decide(request(), 'accept');
		expect(bridge.frames).toMatchObject([{ decision: 'accept' }, { decision: 'decline' }]);
		thread.disconnect();
	});

	it('keeps the refusal of a decision in the receipt when its buttons go or come back without its reason', async () => {
		const offer = { type: 'request.open', v: 1, id: 'permission', session: 'session1', kind: 'permission',
			method: 'hook', status: 'pending', tool: 'Read', arg: 'notes', arg_truncated: false,
			respond: { decisions: ['accept', 'decline'] } };
		const replay = (line: Line) => [...session([], 'blocked', 'permission').slice(0, -1), line, { type: 'session.ready' }];
		const soon = new Date(Date.now() + 60000).toISOString();
		// What happens around the refusal (`refuse`) of an Allow.
		const cases: [string, Line, (thread: Thread, socket: FakeSocket, refuse: () => void) => Promise<void> | void][] = [
			['request closed first', offer, (_, socket, refuse) => {
				feed(socket, { type: 'request.closed', v: 1, id: 'permission', session: 'session1', kind: 'permission', reason: 'gone' });
				refuse();
			}],
			['offer expired first', { ...offer, expires_at: soon }, (_, __, refuse) => {
				vi.spyOn(Date, 'now').mockReturnValue(Date.parse(soon) + 1);
				refuse();
			}],
			['pane left and opened again', offer, async (thread, _, refuse) => {
				refuse();
				thread.disconnect();
				thread.connect();
				await settle();
			}],
			['new snapshot of the same session', offer, (_, socket, refuse) => {
				refuse();
				for (const line of replay(offer).slice(2)) feed(socket, line);
			}]
		];
		for (const [name, line, change] of cases) {
			const bridge = new Bridge(() => replay(line), () => []);
			const thread = threadOf(bridge);
			thread.connect();
			await settle();
			const socket = bridge.sockets[0];
			thread.decide(thread.requests[0], 'accept');
			await change(thread, socket, () =>
				feed(socket, { type: 'command.result', id: bridge.frames[0].id, result: 'refused', reason: 'stale' }));
			expect(thread.requests.some((request) => thread.canDecide(request) && thread.refusal(request)), name).toBe(false);
			expect(thread.status, name).toContain('stale');
			vi.restoreAllMocks();
			thread.disconnect();
		}
	});
});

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

	it('never sends a label answer for a changed turn or a foreign question session', async () => {
		for (const change of [{ turn: 2 }, { session: 'session2' }]) {
			const bridge = new Bridge((index) => {
				const lines = session([{ item: 'one' }]);
				if (index > 0) Object.assign(lines[3], change);
				return lines;
			});
			const { inbox } = inboxWith(bridge, [row('t3')]);
			await inbox.hydrateAll();
			const card = cardOf(inbox, 't3');
			card.pick(0, 0);
			card.send();
			await settle();
			expect(bridge.frames).toEqual([]);
		}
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
		next[2].session = 'new';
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

	it('refuses a queued answer when a refresh withdraws the grant', async () => {
		const bridge = new Bridge(() => withRequest('hook', true));
		const rows = [row('t3'), row('t4')];
		const { inbox, sockets } = inboxWith(bridge, rows);
		await inbox.hydrate(rows[0]);
		const card = cardOf(inbox, 't3');
		card.list.forEach((_, index) => card.pick(index, 0));
		const otherPeek = sockets.peek('t4');
		expect(card.send()).toBe(true);
		const next = terminals(rows);
		next.flags.allowQuestionAnswer = false;
		inbox.replace(next);
		await otherPeek;
		await vi.waitFor(() => expect(card.phase).toBe('refused'));
		expect(bridge.frames).toEqual([]);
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

	it('shows a question without a stable item as text in both views and sends no answer, but trusts an older bridge', async () => {
		for (const [stable, sends] of [[false, 0], [true, 1], [undefined, 1]] as const) {
			const lines = session([{ item: 'tool:1:0' }]).map((line) => line.type === 'question.open' ? { ...line, item_stable: stable } : line);
			const bridge = new Bridge(() => lines);
			const { inbox } = inboxWith(bridge, [row('t3')]);
			const thread = new Thread('t4', { open: bridge.open, allowAnswers: () => true, changed: () => {} });
			await inbox.hydrateAll();
			thread.connect();
			await settle();
			for (const card of [cardOf(inbox, 't3'), thread.cards[0]]) {
				expect(card.list).toEqual(QUESTIONS);
				expect(card.interactive).toBe(sends === 1);
				if (!sends) expect(card.readOnlyNote).toContain('terminal');
				card.pick(0, 0);
				expect(card.send()).toBe(sends === 1);
				await settle();
			}
			expect(bridge.answers()).toHaveLength(2 * sends);
			thread.disconnect();
		}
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
