// The sockets of the inbox: the rules of peekOnce, peekQuestion and sendInboxAnswer in
// packages/servr/server/web/chat-inbox.js, with the WebSocket and the page effects given by the caller (the tests give
// a fake socket). At most one socket runs at a time: a priority serial queue, where an answer goes before the peeks
// that still wait. A peek reads the open question of a waiting pane up to `session.ready` and closes. A send opens its
// own short socket, checks the question or request again at session.ready, and sends one command without retrying.
import type { AnswerPayload, CardState, QuestionRequest } from './cards.ts';
import { isClaudeAgent, isPiAgent, isInboxQuestion, text } from './cards.ts';
import { canAnswerCard, NEEDS } from './inbox.ts';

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

export type QuestionLine = { type: 'question.open'; item: string; turn?: unknown; questions?: unknown; [key: string]: unknown };
export type Found = {
	ok: true;
	session: string | null;
	question: QuestionLine | QuestionRequest | null;
	kind: string | null;
	state: string | null;
	agent: string | null;
	canSend: boolean;
	reason: string | null;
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

// Match chat-cards.js: sort object properties, never the questions or options in an array.
const questionFormKey = (form: unknown) => JSON.stringify(form, (_, value: unknown) =>
	value && typeof value === 'object' && !Array.isArray(value)
		? Object.fromEntries(Object.keys(value).sort().map((key) => [key, (value as Line)[key]]))
		: value);

const sameOffer = (current: QuestionRequest | undefined, latest: Found['question'], questions = current?.questions) =>
	current && latest?.type === 'request.open' && latest.id === current.id && latest.session === current.session
	&& latest.item === current.item && latest.respond.free_text === current.respond.free_text
	&& questionFormKey(latest.questions) === questionFormKey(questions);

// The state of a session that the socket replays: the open questions, the state and the kind of its block.
class Session {
	open = new Map<string, QuestionLine>();
	requests = new Map<string, QuestionRequest>();
	answered = new Map<string, Line>();
	id: string | null = null;
	state: string | null = null;
	kind: string | null = null;
	agent: string | null = null;
	canSend = false;
	reason: string | null = null;

	read(line: Line): void {
		if (line.type === 'hello') {
			this.agent = typeof line.agent === 'string' ? line.agent : null;
			this.canSend = line.can_send === true;
			this.reason = typeof line.read_only_reason === 'string' ? line.read_only_reason : null;
		} else if (line.type === 'session.changed') {
			this.open.clear();
			this.requests.clear();
			this.answered.clear();
			this.id = null;
			this.state = null;
			this.kind = null;
		} else if (line.type === 'session.snapshot' || line.type === 'session.state') {
			if (line.type === 'session.snapshot') this.id = typeof line.session === 'string' ? line.session : null;
			if (typeof line.state === 'string') {
				this.state = line.state;
				this.kind = line.state === 'blocked' ? (typeof line.kind === 'string' ? line.kind : null) : null;
			} else if (typeof line.kind === 'string') {
				this.kind = line.kind;
			}
		} else if (line.type === 'request.open' && typeof line.id === 'string') {
			if (isInboxQuestion(line, this.agent)) this.requests.set(line.id, line);
			else this.requests.delete(line.id);
		} else if (line.type === 'request.closed' && typeof line.id === 'string') {
			this.requests.delete(line.id);
		} else if (line.type === 'question.open' && typeof line.item === 'string') {
			this.open.set(questionKey(line), line as QuestionLine);
		} else if ((line.type === 'question.answered' || line.type === 'item.removed') && typeof line.item === 'string') {
			this.open.delete(questionKey(line));
			if (line.type === 'question.answered') this.answered.set(line.item, line);
			for (const [id, req] of this.requests) if (req.item === line.item) this.requests.delete(id);
		}
	}

	latest(): Found['question'] {
		const question = [...this.open.values()].at(-1) ?? null;
		const [req] = this.requests.values();
		if (this.requests.size === 1 && (isClaudeAgent(this.agent) || isPiAgent(this.agent))
			&& (!req.item || !question || req.item === question.item)) return req;
		return question;
	}

	found(): Found {
		return { ok: true, session: this.id, question: this.latest(), kind: this.kind, state: this.state,
			agent: this.agent, canSend: this.canSend, reason: this.reason };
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
	private readonly answers: (() => Promise<void>)[] = [];
	private readonly localPeeks: (() => Promise<void>)[] = [];
	private readonly remotePeeks: (() => Promise<void>)[] = [];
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
		void this.pump();
	}

	private async pump(): Promise<void> {
		if (this.busy) return;
		this.busy = true;
		try {
			// A new local peek waits for at most the active remote attempt, not its retry.
			while (!this.stopped) {
				const run = this.answers.shift() ?? this.localPeeks.shift() ?? this.remotePeeks.shift();
				if (!run) break;
				await run();
			}
		} finally {
			this.busy = false;
		}
	}

	private slot<T>(fn: () => Promise<T>, queue: (() => Promise<void>)[], stoppedValue: T): Promise<T> {
		return new Promise<T>((resolve, reject) => {
			if (this.stopped) {
				resolve(stoppedValue);
				return;
			}
			queue.push(() => fn().then(resolve, reject));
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
								else session.read(line);
							});
							socket.addEventListener('error', () => open && end(failed));
							socket.addEventListener('close', () => {
								open = false;
								clearTimeout(timer);
							});
						}),
			address.includes('/') ? this.remotePeeks : this.localPeeks,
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

	// Send one answer from an inline card. `replace` draws a new slot when the question is no longer the one
	// of the card (another question, answered elsewhere, no longer blocked).
	sendAnswer(address: string, payload: AnswerPayload, card: CardState, replace: (change: SlotChange) => void): Promise<void> {
		return this.slot(
			() => {
				if (this.stopped) return Promise.resolve();
				return this.run<void>(address, undefined, (socket, finish) => {
					const session = new Session();
					let frameBytes = 64 * 1024;
					let readyOnce = false;
					let sent = false;
					let cmdId: string | null = null;
					let outcomeSeen = false;
					let cardReplaced = false;
					let current = card.request;
					let currentAgent = card.agent;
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
						const next = session.found();
						const latest = next.question;
						const answered = session.answered.get(current ? current.item ?? '' : card.item);
						const asking = (session.state === null || session.state === 'blocked')
							&& (session.kind === null || session.kind === 'question');
						// This socket still owes the original result, but the row may hold a newer draft.
						if (sent && !answered && asking && canAnswerCard(next) && currentAgent === session.agent && sameOffer(current, latest)) return;
						current = undefined;
						cardReplaced = true;
						if (answered) replace({ kind: 'answered', line: answered, state: session.state });
						else if (session.state !== null && session.state !== 'blocked') replace({ kind: 'notBlocked', state: session.state });
						else if (session.kind === 'permission' || session.kind === 'auth') replace({ kind: 'needs', words: NEEDS[session.kind] });
						else if (asking && latest && Array.isArray(latest.questions) && latest.questions.length > 0) {
							if (canAnswerCard(next) && latest.type === 'request.open') current = latest;
							currentAgent = session.agent;
							replace({ kind: 'card', found: next });
						} else replace({ kind: 'plain' });
					};
					const failEnd = () => {
						if (!outcomeSeen) {
							if (!sent) card.setOutcome('refused', 'could not connect to the terminal');
							else card.setLost();
						}
					};
					waitTimer = setTimeout(() => {
						if (!outcomeSeen) card.setOutcome('refused', 'the terminal did not respond in time');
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
							if (sent && line.item === card.item && !cardReplaced) {
								current = undefined;
								cardReplaced = true;
								replace({ kind: 'answered', line, state: session.state });
								if (outcomeSeen) close();
							}
						} else if (line.type === 'session.ready') {
							if (readyOnce) {
								// A later snapshot can confirm the current card or replace it.
								replaceFromSnapshot();
								if (outcomeSeen) close();
								return;
							}
							readyOnce = true;
							const next = session.found();
							const latest = next.question;
							const matches = payload.type === 'request.respond'
								? latest?.type === 'request.open' && latest.id === payload.request_id && latest.session === payload.session
									&& session.agent === card.agent && sameOffer(card.request, latest, card.list)
								: latest?.type === 'question.open' && latest.item === payload.item
									&& card.session === next.session
									&& questionFormKey(latest.questions) === questionFormKey(card.list);
							const stillOpen = matches && !session.answered.has(card.item) &&
								(session.state === null || session.state === 'blocked') &&
								(session.kind === null || session.kind === 'question');
							if (!stillOpen) {
								replaceFromSnapshot();
								close();
								return;
							}
							if (!canAnswerCard(next) || (payload.type === 'question.answer' && !isClaudeAgent(session.agent))) {
								card.setOutcome('refused', 'the stream is read-only');
								close();
								return;
							}
							cmdId = this.nextId();
							const frame = JSON.stringify({ ...payload, id: cmdId });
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
								if (!outcomeSeen) card.setLost();
								close();
							}, SEND_ANSWER_TIMEOUT_MS);
							socket.send(frame);
						} else if (line.type === 'command.result' && sent && line.id === cmdId) {
							outcomeSeen = true;
							clearTimeout(waitTimer);
							// Always finish the original card. The inbox shows its result separately if it left the row.
							card.setOutcome(text(line.result), text(line.reason));
							if (line.result === 'accepted' && !cardReplaced) {
								settleTimer = setTimeout(close, SEND_ANSWERED_SETTLE_MS);
							} else close();
						} else if (line.type === 'servr.error') {
							if (sent && !outcomeSeen) {
								outcomeSeen = true;
								card.setOutcome('refused', 'servr refused the answer frame');
							}
							close();
						} else if (fatal(line)) {
							failEnd();
							close();
						} else {
							if (line.type === 'session.changed') current = undefined;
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
			this.answers,
			undefined
		);
	}
}
