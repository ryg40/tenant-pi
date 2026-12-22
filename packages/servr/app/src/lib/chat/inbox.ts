// The state of the inbox page with no DOM: the rows of the JSON read (chat.ts), the slot of each waiting row (what its
// peek found, its question card, its answer), the state that a socket gave a row, and the hold rule of chat-inbox.js.
// Inbox.svelte draws it; the tests drive it with a fake socket. The sockets and the cards come in the chunk live.ts,
// which the page loads after the list is drawn (attach): until then each waiting row shows the slot of the server.
//
// A reload of the list reads GET /api/v1/chat/terminals again and keeps the page: a card with an unsent pick or a send
// stays as it is (with its pick), every other waiting row is peeked again. An automatic reload (back after 30 seconds
// hidden, a push tap) waits while the owner has an unsent choice, as in chat-inbox.js.
import type { ChatLink, ChatPill, ChatRow, ChatTerminals } from '../client/chat.ts';
import type { AnswerDraft, CardState } from './cards.ts';
import type { Found, InboxSockets, SlotChange } from './sockets.ts';
import type { QueueItem } from './oldest.ts';
import type { Thread } from './thread.ts';

export const NEEDS: Record<string, string> = {
	question: 'Waiting for your answer',
	permission: 'Needs permission in terminal',
	auth: 'Needs login in terminal'
};

// The bridge makes the item of a call with no ID from the turn and a count, so a shorter session file can give it to
// another question. The page then takes no answer. An older bridge does not send the field: its items count as stable.
export const unstableItem = (line: Record<string, unknown>) => line.item_stable === false;

// A label line can omit its session. It cannot contradict the snapshot.
export const matchesQuestion = (line: Record<string, unknown>, session: string | null) => line.type === 'question.open'
	? typeof line.item === 'string' && !!line.item && Number.isFinite(line.turn) && (line.session === undefined || line.session === session)
	: line.type === 'request.open' && line.session === session && (line.turn == null || Number.isFinite(line.turn));

// A writable Pi stream and the verified other-machine exception both allow hooks. Neither allows remote Pi keys.
export const canAnswerCard = ({ canSend, agent, reason, question }: Found, address: string) => {
	if (question && unstableItem(question)) return false;
	const remotePi = address.includes('/') && (agent === 'pi' || agent === 'pi-bolt');
	const hook = question?.type === 'request.open' && question.kind === 'question' && question.method === 'hook';
	return (canSend && (!remotePi || hook)) || (agent === 'pi' && reason === 'other_machine' && hook);
};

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

// The typed texts that the owner cannot edit now. The page draws them with Dismiss, so that no text goes away without a word.
// `key`: the input key of an answer draft (CardState.inputKey).
export type Unsent = { label: string; words: string; forget: () => void; key?: string };
// A pane can change its session while a text waits, so each text names its session: the start of the session ID.
export const unsentLabel = (kind: string, session: string | null | undefined) =>
	session ? `${kind} (session ${session.slice(0, 8)})` : kind;
export const unsentOf = (drafts: Map<string, AnswerDraft>, address: string, shown: CardState[]): Unsent[] =>
	[...drafts].flatMap(([key, draft]) => {
		const words = draft.typed.filter((value) => value.trim()).join('; ');
		return words && draft.address === address && draft.phase !== 'sending' && !shown.some((card) => card.interactive && card.inputKey === key)
			? [{ label: unsentLabel('Unsent answer', draft.session), words, key, forget: () => drafts.delete(key) }] : [];
	});

export type AnswerNotice = { session: string | null; words: string; tone: CardState['tone'] };

export type RowView = {
	row: ChatRow;
	state: string;
	waiting: boolean;
	kind?: string;
	expanded: boolean;
	pills: ChatPill[];
	slot: Slot;
	notices: AnswerNotice[];
	unsent: Unsent[];
};
// `other`: the local block of the panes without a space. It is the last block, below the machines too.
export type BlockView = { key: string; label: string; machine: string | null; other: boolean; meta: string; rows: RowView[] };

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

export const canChat = (row: ChatRow) =>
	(row.chat === 'record' || row.chat === 'guessed') && row.nameHref === '/chat/t/' + row.address;

export const canScreen = (row: ChatRow, allowed: boolean) =>
	allowed && !row.machine && !row.address.includes('/') && (canChat(row) || !!row.screenHref);

// The age of a row in the rail, or '' without a valid time. A clock can be a little behind the one of the bridge.
export const ageOf = (at: number | null, now: number): string => {
	if (at === null || at - now > 60_000) return '';
	const minutes = Math.floor((now - at) / 60_000);
	if (minutes < 1) return 'now';
	if (minutes < 60) return `${minutes}m`;
	const hours = Math.floor(minutes / 60);
	return hours < 48 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
};

export type InboxOptions = {
	live?: Live;
	allowQuestionAnswer: boolean;
	// The owner rail has typed text that is not sent (chat-rail.js), and an input of the page has the focus.
	railDraft?: () => boolean;
	threadDraft?: () => boolean;
	// The threads of the page: their typed texts stay in view here.
	threads?: Map<string, Thread>;
	focused?: () => boolean;
};

export class Inbox {
	data: ChatTerminals;
	sendsInFlight = 0;
	selected = '';
	private revision = 0;
	private readonly liveStates = new Map<string, { state: string; kind: string; revision: number }>();
	private readonly slots = new Map<string, Slot>();
	// The plain link remains usable after a failed peek. A new slot never inherits that error.
	readonly failedPeeks = new WeakSet<Slot>();
	readonly notices = new Map<string, AnswerNotice[]>();
	private readonly drafts = new Map<string, AnswerDraft>();
	private readonly listeners = new Set<() => void>();
	private readonly options: InboxOptions;
	private live: Live | null;

	constructor(data: ChatTerminals, options: InboxOptions) {
		this.data = data;
		this.options = options;
		this.live = options.live ?? null;
		for (const row of this.rows()) this.slots.set(row.address, slotOf(row));
	}

	select(address: string): boolean {
		if (address && !this.rows().some((row) => row.address === address && canChat(row))) return false;
		if (address !== this.selected && this.selected) {
			const old = this.rows().find((row) => row.address === this.selected);
			const prior = this.slot(this.selected);
			if (old?.slot?.peek && this.view(old).waiting && !this.keepCard(prior)) {
				this.slots.set(old.address, slotOf(old));
			}
		}
		this.selected = address;
		this.changed();
		return true;
	}

	// Queue destinations stay on this page. A screen-only pane has a classic
	// link on its inbox row; following it automatically would unload every draft.
	showWaiting(item: Extract<QueueItem, { type: 'pane' }>, held: boolean,
		open: (row: ChatRow) => void, reveal: (row?: ChatRow) => void) {
		const row = this.rows().find((row) => row.address === item.address);
		if (!held && row && this.view(row).waiting && canChat(row) && item.href === row.nameHref) open(row);
		else reveal(row);
	}

	get version() { return this.revision; }

	// A list started before a live state change cannot undo it, even after
	// switching panes. A peek of the old slot can no longer mount a card.
	report(address: string, state: string, kind: string, session?: unknown) {
		if (address !== this.selected || !state) return;
		const slot = this.slot(address);
		const newSession = slot.kind === 'card' && session !== undefined && session !== slot.card.session;
		const old = this.liveStates.get(address);
		if (!newSession && old?.state === state && old.kind === kind) return;
		this.liveStates.set(address, { state, kind, revision: ++this.revision });
		if (newSession || state !== 'blocked' || (slot.kind === 'card' && !slot.card.holdsChoice())) this.slots.set(address, { kind: 'none' });
		this.changed();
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

	// A thread can answer a hidden inbox card. Recheck that slot on return,
	// retaining the input in drafts, not the old permission to send.
	private keepCard(slot?: Slot): slot is Extract<Slot, { kind: 'card' }> {
		return slot?.kind === 'card' && slot.card.holdsChoice()
			&& (slot.card.phase === 'sending' || !this.live?.sockets.reserved(slot.card));
	}

	private cards(): CardState[] {
		return [...this.slots.values()].flatMap((slot) => (slot.kind === 'card' ? [slot.card] : []));
	}

	// The hold rule of chat-inbox.js (hasUnsentChoice): a send in flight, an owner-rail draft, a focused input, or a
	// card with an unsent pick or typed answer, also when only its text is left.
	hasUnsentChoice(): boolean {
		if (this.sendsInFlight > 0) return true;
		if (this.options.railDraft?.() || this.options.threadDraft?.()) return true;
		if (this.options.focused?.()) return true;
		if (this.cards().some((card) => card.holdsChoice())) return true;
		return this.textAddresses.some((address) => this.unsent(address).length)
			|| this.rows().some(({ address }) => this.notices.get(address)?.some((notice) => notice.tone !== 'ok'));
	}

	dismiss(address: string, index: number): void {
		const rest = this.notices.get(address)?.filter((_, i) => i !== index);
		if (rest?.length) this.notices.set(address, rest);
		else this.notices.delete(address);
		this.changed();
	}

	// The panes that can have an unsent text, also the ones that left the list.
	private get textAddresses() {
		return [...[...this.drafts.values()].map((draft) => draft.address), ...(this.options.threads?.keys() ?? [])];
	}

	unsent(address: string): Unsent[] {
		const slot = this.slot(address);
		return [...unsentOf(this.drafts, address, slot.kind === 'card' ? [slot.card] : []),
			...(this.options.threads?.get(address)?.unsent ?? [])];
	}

	// What the page still shows of the panes that left the list.
	get missing() {
		const listed = new Set(this.rows().map((row) => row.address));
		return [...new Set([...this.notices.keys(), ...this.textAddresses])].filter((address) => !listed.has(address))
			.map((address) => ({ address, notices: this.notices.get(address) ?? [], unsent: this.unsent(address) }));
	}

	view(row: ChatRow): RowView {
		const unsent = this.unsent(row.address);
		const notices = this.notices.get(row.address) ?? [];
		const slot = this.slot(row.address);
		const live = this.liveStates.get(row.address);
		const override = live?.state;
		if (override === undefined) {
			return { row, state: row.state, waiting: row.waiting, expanded: slot.kind === 'card', pills: row.pills, slot, notices, unsent };
		}
		const [tone, label] = STATE_PILLS[override] ?? ['idle', 'Idle'];
		return { row, state: override, waiting: override === 'blocked', kind: live?.kind, expanded: slot.kind === 'card', pills: [{ tone, label }], slot, notices, unsent };
	}

	blocks(): BlockView[] {
		const meta = (rows: RowView[], noun: string) => {
			const waiting = rows.filter((row) => row.waiting).length;
			return [...(waiting > 0 ? [`${waiting} waiting`] : []), `${rows.length} ${noun}${rows.length === 1 ? '' : 's'}`].join(' · ');
		};
		const spaces = this.data.groups.map((group, index): BlockView => {
			const rows = group.rows.map((row) => this.view(row));
			return { key: `space:${index}:${group.space ?? ''}`, label: group.space ?? 'Other', machine: null, other: group.space === null, meta: meta(rows, 'pane'), rows };
		});
		// "Other" is the last block, below the machines too (chat_front.page_blocks draws the same order).
		return [
			...spaces.filter((block) => !block.other),
			...this.data.machines.map((block): BlockView => {
				const rows = block.rows.map((row) => this.view(row));
				return { key: `machine:${block.machine}`, label: block.machine, machine: block.machine, other: false, meta: meta(rows, 'coordinator'), rows };
			}),
			...spaces.filter((block) => block.other)
		];
	}

	// A new answer of the read. A card that holds a pick or a send stays, with its row state; each other row takes
	// the slot of the server and is peeked again.
	replace(data: ChatTerminals, started = this.revision): void {
		for (const [address, live] of this.liveStates) {
			const cached = data.list.refreshFailed || data.list.age?.refreshing ||
				(data.list.age && this.data.list.age && data.list.age.at <= this.data.list.age.at);
			if (!cached && address !== this.selected && live.revision <= started) this.liveStates.delete(address);
		}
		const kept = new Map<string, Slot>();
		for (const row of [...data.groups, ...data.machines].flatMap((block) => block.rows)) {
			const old = this.slots.get(row.address);
			if (canChat(row) && data.flags.allowQuestionAnswer && row.slot?.peek
				&& this.keepCard(old)) kept.set(row.address, old);
		}
		this.data = data;
		this.slots.clear();
		for (const row of this.rows()) {
			const live = this.liveStates.get(row.address);
			this.slots.set(row.address, live && live.state !== 'blocked' ? { kind: 'none' } : kept.get(row.address) ?? slotOf(row));
		}
		if (!this.rows().some((row) => row.address === this.selected && canChat(row))) this.selected = '';
		this.changed();
	}

	// The waiting rows that the page peeks: the ones with a peek slot that shows the server fallback.
	pending(): ChatRow[] {
		return this.rows().filter((row) => {
			const slot = this.slots.get(row.address);
			return canChat(row) && row.address !== this.selected && row.slot?.peek && slot?.kind === 'fallback';
		});
	}

	retryPeek(row: ChatRow) {
		if (this.stopped || !this.rows().includes(row) || !this.failedPeeks.has(this.slot(row.address))) return;
		this.slots.set(row.address, slotOf(row));
		this.changed();
		void this.hydrate(row);
	}

	// Peek one waiting row and draw what it holds (hydrateSlot of chat-inbox.js). A result for a slot that changed
	// meanwhile (a reload of the list) changes nothing.
	async hydrate(row: ChatRow): Promise<void> {
		const live = this.live;
		if (!live || !canChat(row) || row.address === this.selected) return;
		const before = this.slots.get(row.address);
		if (before?.kind !== 'fallback' || !before.peek) return;
		const found = await live.sockets.peek(row.address);
		if (live.sockets.stopped || this.slots.get(row.address) !== before || this.selected === row.address) return;
		const href = threadHrefOf(row);
		if (!found.ok) {
			const link: Slot = { kind: 'plain', href };
			this.failedPeeks.add(link);
			this.slots.set(row.address, link);
		} else if (found.state !== null && found.state !== 'blocked') this.notBlocked(row.address, found.state);
		else if (found.kind === 'permission' || found.kind === 'auth') this.slots.set(row.address, { ...before, badge: NEEDS[found.kind] });
		else if ((found.kind === null || found.kind === 'question') && Array.isArray(found.question?.questions) && found.question.questions.length > 0) {
			this.mountCard(row, found);
		} else if (found.kind === 'question') this.slots.set(row.address, { ...before, badge: NEEDS.question });
		else this.slots.set(row.address, { kind: 'plain', href });
		this.changed();
	}

	async hydrateAll(): Promise<void> {
		// rows() lists the local blocks before the remote blocks, so the local rows are peeked first.
		for (const row of this.pending()) {
			if (!this.live || this.live.sockets.stopped) break;
			await this.hydrate(row);
		}
	}

	private notBlocked(address: string, state: string): void {
		this.liveStates.set(address, { state, kind: '', revision: ++this.revision });
		this.slots.set(address, { kind: 'none' });
	}

	mountCard(row: ChatRow, found: Found): CardState | null {
		const live = this.live;
		if (!live) return null;
		const href = threadHrefOf(row);
		if (!found.question || !matchesQuestion(found.question, found.session)) {
			this.slots.set(row.address, { kind: 'plain', href });
			return null;
		}
		const remoteMachine = row.address.includes('/') ? row.address.split('/', 1)[0] : '';
		const granted = this.options.allowQuestionAnswer && this.data.flags.allowQuestionAnswer && canAnswerCard(found, row.address);
		const canReply = granted && live.sockets.available(row.address, found);
		const card = new live.CardState(found.question.questions, {
			drafts: this.drafts,
			address: row.address,
			item: found.question.item,
			unstable: unstableItem(found.question),
			session: found.session,
			request: found.question.type === 'request.open' ? found.question : undefined,
			turn: found.question.turn,
			threadHref: href,
			agent: found.agent,
			remoteMachine,
			canSend: canReply,
			onSend: canReply
				? (payload, controller) => {
						const slot = this.slot(row.address);
						const currentCard = () => this.options.allowQuestionAnswer && this.data.flags.allowQuestionAnswer
							&& this.slot(row.address) === slot && slot.kind === 'card' && slot.card === controller;
						if (!currentCard()) {
							controller.setOutcome('refused', 'the question changed');
							return;
						}
						// Navigation hides the inbox but does not cancel a tap. Keep its actual
						// result, even if a list refresh later replaces the card or removes the row.
						let receipt: AnswerNotice | undefined;
						let recorded = false;
						const remember = () => {
							if (!receipt || recorded || (!this.selected && this.slot(row.address) === slot)) return;
							recorded = true;
							const prior = this.notices.get(row.address) ?? [];
							this.notices.set(row.address, [...prior, receipt]);
							this.changed();
						};
						const off = controller.subscribe(() => {
							if (controller.phase === 'sending') return;
							off();
							receipt = { session: controller.session, words: controller.status, tone: controller.tone };
							remember();
						});
						this.sendsInFlight += 1;
						this.changed();
						void live.sockets
							.sendAnswer(row.address, payload, controller, currentCard, (change) => {
								if (this.slot(row.address) === slot) this.apply(row, change);
							})
							.finally(() => {
								if (!receipt) controller.setOutcome('refused', 'could not connect to the terminal');
								// question.answered can detach a card after command.result.
								remember();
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
			this.liveStates.set(row.address, { state, kind: '', revision: ++this.revision });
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
