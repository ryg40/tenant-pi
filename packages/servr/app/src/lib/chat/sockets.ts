// The sockets of the inbox: the rules of peekOnce, peekQuestion and sendInboxAnswer in
// packages/servr/server/web/chat-inbox.js, with the WebSocket and the page effects given by the caller (the tests give
// a fake socket). At most one socket runs at a time: a priority serial queue, where an answer goes before the peeks
// that still wait. A peek reads the open question of a waiting pane up to `session.ready` and closes. A send opens its
// own short socket, checks at `session.ready` that the item of the card is still the open question, sends one
// `question.answer`, shows the outcome of the bridge (accepted, refused, unconfirmed) and never tries again.
import type { AnswerPayload, CardState } from './cards.ts';
import { text } from './cards.ts';
import { NEEDS } from './inbox.ts';

export const PEEK_TIMEOUT_MS = 3000;
export const PEEK_CLOSE_WAIT_MS = 2500;
export const PEEK_RETRY_DELAY_MS = 600;
export const SEND_CONNECT_TIMEOUT_MS = 5000;
export const SEND_ANSWER_TIMEOUT_MS = 45000;
export const SEND_ANSWERED_SETTLE_MS = 1500;
export const QUESTION_ANSWER_BYTES = 16 * 1024;
const CONNECTING = 0;
const OPEN = 1;
const CLOSED = 3;

// The part of a WebSocket that the inbox uses.
export type SocketLike = {
	readyState: number;
	send(data: string): void;
	close(code?: number): void;
	addEventListener(type: 'message', listener: (event: { data: unknown }) => void): void;
	addEventListener(type: 'error' | 'close', listener: () => void): void;
};
export type OpenSocket = (url: string) => SocketLike;

export type QuestionLine = { item: string; turn?: unknown; questions?: unknown; [key: string]: unknown };
export type Found = {
	ok: true;
	question: QuestionLine | null;
	kind: string | null;
	state: string | null;
	agent: string | null;
	canSend: boolean;
};
export type PeekResult = Found | { ok: false };

// What the slot of a row shows after a socket answer (Inbox.svelte draws it).
export type SlotChange =
	| { kind: 'answered'; line: Record<string, unknown>; state: string | null }
	| { kind: 'notBlocked'; state: string }
	| { kind: 'needs'; words: string }
	| { kind: 'card'; found: Found }
	| { kind: 'plain' };

type Line = Record<string, unknown>;
const parse = (data: unknown): Line | null => {
	try {
		const line: unknown = JSON.parse(String(data));
		return line && typeof line === 'object' && !Array.isArray(line) ? (line as Line) : null;
	} catch {
		return null;
	}
};
const questionKey = (line: Line) => JSON.stringify([line.turn, line.item]);

// The state of a session that the socket replays: the open questions, the state and the kind of its block.
class Session {
	open = new Map<string, QuestionLine>();
	answered = new Map<string, Line>();
	state: string | null = null;
	kind: string | null = null;
	agent: string | null = null;
	canSend = false;

	read(line: Line): void {
		if (line.type === 'hello') {
			this.agent = typeof line.agent === 'string' ? line.agent : null;
			this.canSend = line.can_send === true;
		} else if (line.type === 'session.changed') {
			this.open.clear();
			this.answered.clear();
			this.state = null;
			this.kind = null;
		} else if (line.type === 'session.snapshot' || line.type === 'session.state') {
			if (typeof line.state === 'string') {
				this.state = line.state;
				this.kind = line.state === 'blocked' ? (typeof line.kind === 'string' ? line.kind : null) : null;
			} else if (typeof line.kind === 'string') {
				this.kind = line.kind;
			}
		} else if (line.type === 'question.open' && typeof line.item === 'string') {
			this.open.set(questionKey(line), line as QuestionLine);
		} else if (line.type === 'question.answered' && typeof line.item === 'string') {
			this.open.delete(questionKey(line));
			this.answered.set(line.item, line);
		} else if (line.type === 'item.removed' && typeof line.item === 'string') {
			this.open.delete(questionKey(line));
		}
	}

	latest(): QuestionLine | null {
		const items = [...this.open.values()];
		return items.length ? items[items.length - 1] : null;
	}

	found(): Found {
		return { ok: true, question: this.latest(), kind: this.kind, state: this.state, agent: this.agent, canSend: this.canSend };
	}
}

const fatal = (line: Line) => line.type === 'exit' || line.type === 'servr.closed' || (line.type === 'error' && line.fatal === true);

export type SocketsOptions = {
	open: OpenSocket;
	// The socket address of a pane: /chat/ws/<address> on the host of the page.
	url?: (address: string) => string;
	nextId?: () => string;
};

let idBase = '';
let commandSeq = 0;
const defaultNextId = () => {
	idBase ||= Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join('');
	commandSeq += 1;
	return `${idBase}-q${commandSeq}`;
};

export class InboxSockets {
	stopped = false;
	private active: SocketLike | null = null;
	private readonly high: (() => Promise<void>)[] = [];
	private readonly normal: (() => Promise<void>)[] = [];
	private busy = false;
	private readonly open: OpenSocket;
	private readonly url: (address: string) => string;
	private readonly nextId: () => string;

	constructor(options: SocketsOptions) {
		this.open = options.open;
		this.url =
			options.url ??
			((address) => `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/chat/ws/${address}`);
		this.nextId = options.nextId ?? defaultNextId;
	}

	// The page hides: close the socket that runs; the queue waits for resume().
	stop(): void {
		this.stopped = true;
		const socket = this.active;
		this.active = null;
		try {
			socket?.close(1000);
		} catch {
			// Ignore close errors on unload.
		}
	}

	resume(): void {
		this.stopped = false;
		if (this.high.length > 0 || this.normal.length > 0) void this.pump();
	}

	private async pump(): Promise<void> {
		if (this.busy) return;
		this.busy = true;
		try {
			while (!this.stopped && (this.high.length > 0 || this.normal.length > 0)) {
				const run = this.high.length > 0 ? this.high.shift()! : this.normal.shift()!;
				await run();
			}
		} finally {
			this.busy = false;
		}
	}

	private slot<T>(fn: () => Promise<T>, highPriority: boolean, stoppedValue: T): Promise<T> {
		return new Promise<T>((resolve, reject) => {
			if (this.stopped) {
				resolve(stoppedValue);
				return;
			}
			(highPriority ? this.high : this.normal).push(() => fn().then(resolve, reject));
			void this.pump();
		});
	}

	// One socket with the close rule of the inbox: `finish` closes the socket and resolves after its close event, or
	// after PEEK_CLOSE_WAIT_MS, so the next socket never overlaps a bridge that shuts down.
	private run<T>(address: string, fallback: T, body: (socket: SocketLike, finish: (value: T) => void) => void): Promise<T> {
		return new Promise<T>((resolve) => {
			let socket: SocketLike;
			try {
				socket = this.open(this.url(address));
			} catch {
				resolve(fallback);
				return;
			}
			this.active = socket;
			let settled = false;
			let resolved = false;
			let result = fallback;
			let closeTimer: ReturnType<typeof setTimeout> | undefined;
			const done = () => {
				if (resolved) return;
				resolved = true;
				clearTimeout(closeTimer);
				if (this.active === socket) this.active = null;
				resolve(result);
			};
			const finish = (value: T) => {
				if (settled) return;
				settled = true;
				result = value;
				if (socket.readyState === CLOSED) {
					done();
					return;
				}
				try {
					if (socket.readyState === OPEN || socket.readyState === CONNECTING) socket.close(1000);
				} catch {
					// Ignore close errors.
				}
				closeTimer = setTimeout(done, PEEK_CLOSE_WAIT_MS);
			};
			socket.addEventListener('close', () => {
				settled = true;
				done();
			});
			body(socket, finish);
		});
	}

	private peekOnce(address: string): Promise<PeekResult> {
		const failed: PeekResult = { ok: false };
		return this.slot(
			() =>
				this.stopped
					? Promise.resolve(failed)
					: this.run<PeekResult>(address, failed, (socket, finish) => {
							const session = new Session();
							let open = true;
							const end = (value: PeekResult) => {
								open = false;
								clearTimeout(timer);
								finish(value);
							};
							const timer = setTimeout(() => end(failed), PEEK_TIMEOUT_MS);
							socket.addEventListener('message', (event) => {
								if (!open) return;
								const line = parse(event.data);
								if (!line) return;
								if (line.type === 'session.ready') end(session.found());
								else if (fatal(line)) end(failed);
								else if (line.type !== 'question.answered') session.read(line);
								else if (typeof line.item === 'string') session.open.delete(questionKey(line));
							});
							socket.addEventListener('error', () => open && end(failed));
							socket.addEventListener('close', () => {
								open = false;
								clearTimeout(timer);
							});
						}),
			false,
			failed
		);
	}

	// Peek once, and once more after a short wait when the first peek fails (a 503 while a slot closes).
	async peek(address: string): Promise<PeekResult> {
		const first = await this.peekOnce(address);
		if (this.stopped || first.ok) return first;
		await new Promise((resolve) => setTimeout(resolve, PEEK_RETRY_DELAY_MS));
		if (this.stopped) return first;
		return this.peekOnce(address);
	}

	// Send one `question.answer` of an inline card. `replace` draws a new slot when the question is no longer the one
	// of the card (another question, answered elsewhere, no longer blocked).
	sendAnswer(address: string, payload: AnswerPayload, card: CardState, replace: (change: SlotChange) => void): Promise<void> {
		return this.slot(
			() => {
				if (this.stopped || address.includes('/')) {
					if (address.includes('/')) card.setOutcome('refused', 'the stream is read-only');
					return Promise.resolve();
				}
				return this.run<void>(address, undefined, (socket, finish) => {
					const session = new Session();
					let frameBytes = 64 * 1024;
					let readyOnce = false;
					let sent = false;
					let cmdId: string | null = null;
					let outcomeSeen = false;
					let cardReplaced = false;
					let closed = false;
					let waitTimer: ReturnType<typeof setTimeout> | undefined;
					let settleTimer: ReturnType<typeof setTimeout> | undefined;
					const close = () => {
						if (closed) return;
						closed = true;
						clearTimeout(waitTimer);
						clearTimeout(settleTimer);
						finish(undefined);
					};
					const replaceFromSnapshot = () => {
						cardReplaced = true;
						const answered = session.answered.get(payload.item);
						if (answered) replace({ kind: 'answered', line: answered, state: session.state });
						else if (session.state !== null && session.state !== 'blocked') replace({ kind: 'notBlocked', state: session.state });
						else if (session.kind === 'permission' || session.kind === 'auth') replace({ kind: 'needs', words: NEEDS[session.kind] });
						else {
							const latest = session.latest();
							if ((session.kind === null || session.kind === 'question') && latest && Array.isArray(latest.questions) && latest.questions.length > 0) {
								replace({ kind: 'card', found: session.found() });
							} else replace({ kind: 'plain' });
						}
					};
					const failEnd = () => {
						if (!outcomeSeen && !cardReplaced) {
							if (!sent) card.setOutcome('refused', 'could not connect to the terminal');
							else card.setLost();
						}
					};
					waitTimer = setTimeout(() => {
						if (!outcomeSeen && !cardReplaced) card.setOutcome('refused', 'the terminal did not respond in time');
						close();
					}, SEND_CONNECT_TIMEOUT_MS);

					socket.addEventListener('message', (event) => {
						if (closed) return;
						const line = parse(event.data);
						if (!line) return;
						if (line.type === 'servr.hello') {
							const limits = line.limits && typeof line.limits === 'object' ? (line.limits as Line) : {};
							if (typeof limits.command_bytes === 'number' && Number.isFinite(limits.command_bytes)) frameBytes = limits.command_bytes;
						} else if (line.type === 'question.answered' && typeof line.item === 'string') {
							session.read(line);
							if (sent && line.item === payload.item && !cardReplaced) {
								cardReplaced = true;
								replace({ kind: 'answered', line, state: session.state });
								if (outcomeSeen) close();
							}
						} else if (line.type === 'session.ready') {
							if (readyOnce) {
								// A new snapshot after the send: draw its state in place of the card.
								replaceFromSnapshot();
								if (outcomeSeen) close();
								return;
							}
							readyOnce = true;
							const latest = session.latest();
							const stillOpen =
								!session.answered.has(payload.item) &&
								(session.state === null || session.state === 'blocked') &&
								(session.kind === null || session.kind === 'question') &&
								latest !== null &&
								latest.item === payload.item;
							if (!stillOpen) {
								replaceFromSnapshot();
								close();
								return;
							}
							if (!session.canSend || session.agent !== 'claude-code') {
								card.setOutcome('refused', 'the stream is read-only');
								close();
								return;
							}
							cmdId = this.nextId();
							const frame = JSON.stringify({ type: 'question.answer', id: cmdId, item: payload.item, answers: payload.answers });
							const bytes = new TextEncoder().encode(frame).length;
							const limit = Math.min(frameBytes, QUESTION_ANSWER_BYTES);
							if (bytes > limit) {
								card.setOutcome('refused', `the answer is too long (${bytes} bytes, at most ${limit})`);
								close();
								return;
							}
							sent = true;
							clearTimeout(waitTimer);
							waitTimer = setTimeout(() => {
								if (!outcomeSeen && !cardReplaced) card.setLost();
								close();
							}, SEND_ANSWER_TIMEOUT_MS);
							socket.send(frame);
						} else if (line.type === 'command.result' && sent && line.id === cmdId) {
							outcomeSeen = true;
							clearTimeout(waitTimer);
							if (line.result === 'accepted') {
								if (cardReplaced) close();
								else {
									card.setOutcome('accepted', '');
									settleTimer = setTimeout(close, SEND_ANSWERED_SETTLE_MS);
								}
							} else {
								if (!cardReplaced) card.setOutcome(line.result === 'refused' ? 'refused' : 'unconfirmed', text(line.reason));
								close();
							}
						} else if (line.type === 'servr.error') {
							if (sent && !outcomeSeen && !cardReplaced) {
								outcomeSeen = true;
								card.setOutcome('refused', 'servr refused the answer frame');
							}
							close();
						} else if (fatal(line)) {
							failEnd();
							close();
						} else {
							session.read(line);
						}
					});
					socket.addEventListener('error', () => {
						if (closed) return;
						failEnd();
						close();
					});
					socket.addEventListener('close', () => {
						if (!closed) failEnd();
						closed = true;
						clearTimeout(waitTimer);
						clearTimeout(settleTimer);
					});
				});
			},
			true,
			undefined
		);
	}
}
