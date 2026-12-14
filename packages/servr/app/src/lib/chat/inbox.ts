// The state of the inbox page with no DOM: the rows of the JSON read (chat.ts), the slot of each waiting row (what its
// peek found, its question card, its answer), the state that a socket gave a row, and the hold rule of chat-inbox.js.
// Inbox.svelte draws it; the tests drive it with a fake socket. The sockets and the cards come in the chunk live.ts,
// which the page loads after the list is drawn (attach): until then each waiting row shows the slot of the server.
//
// A reload of the list reads GET /api/v1/chat/terminals again and keeps the page: a card with an unsent pick or a send
// stays as it is (with its pick), every other waiting row is peeked again. An automatic reload (back after 30 seconds
// hidden, a push tap) waits while the owner has an unsent choice, as in chat-inbox.js.
import type { ChatLink, ChatPill, ChatRow, ChatTerminals } from '../client/chat.ts';
import type { CardState } from './cards.ts';
import type { Found, InboxSockets, SlotChange } from './sockets.ts';

export const NEEDS: Record<string, string> = {
	question: 'Waiting for your answer',
	permission: 'Needs permission in terminal',
	auth: 'Needs login in terminal'
};

// Match the thread's canAnswerCard: a remote Pi stream can answer its hook, not the underlying question.open.
export const canAnswerCard = ({ canSend, agent, reason, question }: Found) => canSend
	|| (agent === 'pi' && reason === 'other_machine' && question?.type === 'request.open'
		&& question.kind === 'question' && question.method === 'hook');

const words = (value: unknown): string => (typeof value === 'string' ? value : '');

// The words of a question that was answered or cancelled while the card was open.
export const answeredWords = (line: Record<string, unknown> | null | undefined): string => {
	const answers = Array.isArray(line?.answers) ? (line.answers as unknown[]).filter((a) => a && typeof a === 'object') : [];
	const picked = (answers as Record<string, unknown>[])
		.flatMap((a) => [...(Array.isArray(a.selected) ? a.selected.map(words) : []), words(a.custom_text)])
		.filter(Boolean);
	if (line?.state === 'cancelled') return 'Question cancelled.';
	return picked.length ? `Answered: ${picked.join('; ')}` : 'Question answered.';
};

// The part of the page that comes in live.ts.
export type Live = { sockets: InboxSockets; CardState: typeof CardState };

export type Slot =
	| { kind: 'fallback'; badge: string; link: ChatLink | null; peek: boolean }
	| { kind: 'card'; card: CardState }
	| { kind: 'plain'; href: string }
	| { kind: 'answered'; words: string; href: string }
	| { kind: 'none' };

type AnswerNotice = { words: string; tone: CardState['tone'] };

export type RowView = {
	row: ChatRow;
	state: string;
	waiting: boolean;
	expanded: boolean;
	pills: ChatPill[];
	slot: Slot;
	notices: AnswerNotice[];
};
export type BlockView = { key: string; label: string; machine: string | null; meta: string; rows: RowView[] };

const STATE_PILLS: Record<string, [ChatPill['tone'], string]> = {
	blocked: ['waiting', 'Waiting'],
	working: ['working', 'Working'],
	idle: ['idle', 'Idle'],
	done: ['idle', 'Done'],
	error: ['error', 'Error']
};

const threadHrefOf = (row: ChatRow): string => (row.slot?.peek ? (row.slot.link?.href ?? '') : '');
const slotOf = (row: ChatRow): Slot =>
	row.slot ? { kind: 'fallback', badge: row.slot.badge, link: row.slot.link, peek: row.slot.peek } : { kind: 'none' };

export type InboxOptions = {
	live?: Live;
	allowQuestionAnswer: boolean;
	// The owner rail has typed text that is not sent (chat-rail.js), and an input of the page has the focus.
	railDraft?: () => boolean;
	focused?: () => boolean;
};

export class Inbox {
	data: ChatTerminals;
	sendsInFlight = 0;
	private readonly slots = new Map<string, Slot>();
	private readonly notices = new Map<string, AnswerNotice[]>();
	private readonly states = new Map<string, string>();
	private readonly listeners = new Set<() => void>();
	private readonly options: InboxOptions;
	private live: Live | null;

	constructor(data: ChatTerminals, options: InboxOptions) {
		this.data = data;
		this.options = options;
		this.live = options.live ?? null;
		for (const row of this.rows()) this.slots.set(row.address, slotOf(row));
	}

	attach(live: Live): void {
		this.live = live;
	}

	get stopped(): boolean {
		return this.live?.sockets.stopped ?? false;
	}

	subscribe(listener: () => void): () => void {
		this.listeners.add(listener);
		return () => this.listeners.delete(listener);
	}

	changed(): void {
		for (const listener of this.listeners) listener();
	}

	rows(): ChatRow[] {
		return [...this.data.groups, ...this.data.machines].flatMap((block) => block.rows);
	}

	slot(address: string): Slot {
		return this.slots.get(address) ?? { kind: 'none' };
	}

	private cards(): CardState[] {
		return [...this.slots.values()].flatMap((slot) => (slot.kind === 'card' ? [slot.card] : []));
	}

	// The hold rule of chat-inbox.js (hasUnsentChoice): a send in flight, an owner-rail draft, a focused input, or a
	// card with an unsent pick or typed answer.
	hasUnsentChoice(): boolean {
		if (this.sendsInFlight > 0) return true;
		if (this.options.railDraft?.()) return true;
		if (this.options.focused?.()) return true;
		if (this.cards().some((card) => card.holdsChoice())) return true;
		return this.rows().some((row) => this.notices.get(row.address)?.some((notice) => notice.tone !== 'ok'));
	}

	dismiss(address: string, index: number): void {
		this.notices.get(address)?.splice(index, 1);
		this.changed();
	}

	view(row: ChatRow): RowView {
		const notices = this.notices.get(row.address) ?? [];
		const slot = this.slot(row.address);
		const override = this.states.get(row.address);
		if (override === undefined) {
			return { row, state: row.state, waiting: row.waiting, expanded: slot.kind === 'card', pills: row.pills, slot, notices };
		}
		const [tone, label] = STATE_PILLS[override] ?? ['idle', 'Idle'];
		return { row, state: override, waiting: false, expanded: false, pills: [{ tone, label }], slot, notices };
	}

	blocks(): BlockView[] {
		const meta = (rows: RowView[], noun: string) => {
			const waiting = rows.filter((row) => row.waiting).length;
			return [...(waiting > 0 ? [`${waiting} waiting`] : []), `${rows.length} ${noun}${rows.length === 1 ? '' : 's'}`].join(' · ');
		};
		return [
			...this.data.groups.map((group, index) => {
				const rows = group.rows.map((row) => this.view(row));
				return { key: `space:${index}:${group.space ?? ''}`, label: group.space ?? 'Other', machine: null, meta: meta(rows, 'pane'), rows };
			}),
			...this.data.machines.map((block) => {
				const rows = block.rows.map((row) => this.view(row));
				return { key: `machine:${block.machine}`, label: block.machine, machine: block.machine, meta: meta(rows, 'coordinator'), rows };
			})
		];
	}

	// A new answer of the read. A card that holds a pick or a send stays, with its row state; each other row takes
	// the slot of the server and is peeked again.
	replace(data: ChatTerminals): void {
		const kept = new Map<string, Slot>();
		for (const row of [...data.groups, ...data.machines].flatMap((block) => block.rows)) {
			const old = this.slots.get(row.address);
			if (row.slot?.peek && old?.kind === 'card' && old.card.holdsChoice()) kept.set(row.address, old);
		}
		this.data = data;
		this.slots.clear();
		for (const [address] of this.states) if (!kept.has(address)) this.states.delete(address);
		for (const row of this.rows()) this.slots.set(row.address, kept.get(row.address) ?? slotOf(row));
		this.changed();
	}

	// One row from a new answer of the read (freshRow of chat-inbox.js): in place of its old row, or at the top of the
	// first group. The rest of the page stays. False when the answer has no such row.
	putRow(data: ChatTerminals, address: string): boolean {
		const fresh = [...data.groups, ...data.machines].flatMap((block) => block.rows).find((row) => row.address === address);
		if (!fresh) return false;
		let placed = false;
		for (const block of [...this.data.groups, ...this.data.machines]) {
			const index = block.rows.findIndex((row) => row.address === address);
			if (index >= 0) {
				block.rows[index] = fresh;
				placed = true;
			}
		}
		if (!placed) {
			if (this.data.groups.length === 0) this.data.groups.push({ space: null, rows: [] });
			this.data.groups[0].rows.unshift(fresh);
		}
		this.states.delete(address);
		this.slots.set(address, slotOf(fresh));
		this.changed();
		return true;
	}

	// The waiting rows that the page peeks: the ones with a peek slot that shows the server fallback.
	pending(): ChatRow[] {
		return this.rows().filter((row) => {
			const slot = this.slots.get(row.address);
			return row.slot?.peek && slot?.kind === 'fallback';
		});
	}

	// Peek one waiting row and draw what it holds (hydrateSlot of chat-inbox.js). A result for a slot that changed
	// meanwhile (a reload of the list) changes nothing.
	async hydrate(row: ChatRow): Promise<void> {
		const live = this.live;
		if (!live) return;
		const before = this.slots.get(row.address);
		if (before?.kind !== 'fallback' || !before.peek) return;
		const found = await live.sockets.peek(row.address);
		if (live.sockets.stopped || this.slots.get(row.address) !== before) return;
		const href = threadHrefOf(row);
		if (!found.ok) this.slots.set(row.address, { kind: 'plain', href });
		else if (found.state !== null && found.state !== 'blocked') this.notBlocked(row.address, found.state);
		else if (found.kind === 'permission' || found.kind === 'auth') this.slots.set(row.address, { ...before, badge: NEEDS[found.kind] });
		else if ((found.kind === null || found.kind === 'question') && Array.isArray(found.question?.questions) && found.question.questions.length > 0) {
			this.mountCard(row, found);
		} else if (found.kind === 'question') this.slots.set(row.address, { ...before, badge: NEEDS.question });
		else this.slots.set(row.address, { kind: 'plain', href });
		this.changed();
	}

	async hydrateAll(): Promise<void> {
		// putRow can prepend a new remote row before the local rows.
		const remote = (row: ChatRow) => Number(row.address.includes('/'));
		for (const row of this.pending().sort((a, b) => remote(a) - remote(b))) {
			if (!this.live || this.live.sockets.stopped) break;
			await this.hydrate(row);
		}
	}

	private notBlocked(address: string, state: string): void {
		this.states.set(address, state);
		this.slots.set(address, { kind: 'none' });
	}

	mountCard(row: ChatRow, found: Found): CardState | null {
		const live = this.live;
		if (!live) return null;
		const remoteMachine = row.address.includes('/') ? row.address.split('/', 1)[0] : '';
		const canReply = this.options.allowQuestionAnswer && canAnswerCard(found);
		const href = threadHrefOf(row);
		const card = new live.CardState(found.question?.questions, {
			address: row.address,
			item: found.question?.item,
			session: found.session,
			request: found.question?.type === 'request.open' ? found.question : undefined,
			turn: found.question?.turn,
			threadHref: href,
			agent: found.agent,
			remoteMachine,
			canSend: canReply,
			onSend: canReply
				? (payload, controller) => {
						this.sendsInFlight += 1;
						this.changed();
						void live.sockets
							.sendAnswer(row.address, payload, controller, (change) => this.apply(row, change))
							.finally(() => {
								// A fresh snapshot or question.answered can replace the card before command.result.
								// A mismatch before send leaves the old card in 'sending' with no result to show.
								const current = this.slot(row.address);
								if (controller.phase !== 'sending' && (current.kind !== 'card' || current.card !== controller)) {
									const prior = this.notices.get(row.address) ?? [];
									this.notices.set(row.address, [...prior, { words: controller.status, tone: controller.tone }]);
								}
								this.sendsInFlight -= 1;
								this.changed();
							});
					}
				: null
		});
		this.slots.set(row.address, { kind: 'card', card });
		return card;
	}

	// A socket answer that replaces the card of a row (applySnapshotReplacement of chat-inbox.js).
	apply(row: ChatRow, change: SlotChange): void {
		const href = threadHrefOf(row);
		if (change.kind === 'answered') {
			const state = change.state && change.state !== 'blocked' ? change.state : 'working';
			this.states.set(row.address, state);
			this.slots.set(row.address, { kind: 'answered', words: answeredWords(change.line), href });
		} else if (change.kind === 'notBlocked') this.notBlocked(row.address, change.state);
		else if (change.kind === 'needs') this.slots.set(row.address, { kind: 'fallback', badge: change.words, link: href ? { href, words: 'Open thread' } : null, peek: true });
		else if (change.kind === 'card') this.mountCard(row, change.found);
		else this.slots.set(row.address, { kind: 'plain', href });
		this.changed();
	}
}

// The automatic reload of the list (back after 30 seconds hidden, a push tap): it waits while `held()` (the hold rule
// of the inbox), and runs once when the hold ends (retry). `seek`: the page moves to the oldest item after the reload.
export function autoReload(held: () => boolean, run: (seek: boolean) => void) {
	let pending = false;
	let seek = false;
	const request = (withSeek = false) => {
		seek ||= withSeek;
		if (held()) {
			pending = true;
			return;
		}
		pending = false;
		const now = seek;
		seek = false;
		run(now);
	};
	return {
		request,
		// A hold can have ended (a click, a focus that left an input, a draft that was sent or cleared).
		retry: () => {
			if (pending) request();
		},
		pending: () => pending
	};
}
