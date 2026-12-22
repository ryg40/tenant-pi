// QuestionCard.svelte draws the same choices as chat-cards.js. Claude Code question.open sends labels only.
// A pending keys or hook request with respond.free_text true takes an "Other" answer via request.respond.

export type QuestionOption = { label?: unknown; description?: unknown; preview?: unknown };
export type Question = { question?: unknown; header?: unknown; multi_select?: unknown; options?: unknown };
export type Answer = { question_index: number; selected: string[]; custom_text?: string | null };
export type QuestionRequest = {
	type: 'request.open';
	kind: 'question';
	status: 'pending';
	respond: { free_text?: boolean };
	id: string;
	session: string;
	method: 'hook' | 'keys';
	item?: string;
	turn?: unknown;
	questions: Question[];
};
export type AnswerPayload =
	| { type: 'question.answer'; item: string; answers: Answer[] }
	| { v: 1; type: 'request.respond'; request_id: string; session: string; decision: 'accept'; answers: Answer[] };
export type Phase = 'idle' | 'sending' | 'accepted' | 'refused' | 'unconfirmed' | 'lost';
export type Tone = '' | 'warn' | 'wait' | 'ok' | 'bad';

const MAX_QUESTIONS = 12;
const MAX_OPTIONS = 9;
const MAX_ITEM_BYTES = 256;
const MAX_LABEL_BYTES = 1024;
export const MAX_FRAME_BYTES = 16 * 1024;
const ENCODER = new TextEncoder();
export const utf8Bytes = (value: unknown): number => ENCODER.encode(String(value ?? '')).length;
export const text = (value: unknown): string => (typeof value === 'string' ? value : '');
const sentence = (words: string): string => (/[.!?]$/.test(words) ? words : `${words}.`);

export const isClaudeAgent = (agent: unknown): boolean => agent === 'claude-code';
export const isPiAgent = (agent: unknown): boolean => agent === 'pi' || agent === 'pi-bolt';

const optionsOf = (q: Question | undefined): QuestionOption[] => (Array.isArray(q?.options) ? (q.options as QuestionOption[]) : []);

export const isQuestionFormSupported = (questions: unknown): boolean => {
	if (!Array.isArray(questions) || questions.length < 1 || questions.length > MAX_QUESTIONS) return false;
	for (const q of questions as Question[]) {
		if (!q || typeof q !== 'object') return false;
		if (!Array.isArray(q.options) || q.options.length < 1 || q.options.length > MAX_OPTIONS) return false;
		const seen = new Set<string>();
		for (const opt of q.options as QuestionOption[]) {
			if (!opt || typeof opt !== 'object') return false;
			const label = text(opt.label);
			if (!label || label.includes('\0') || seen.has(label)) return false;
			seen.add(label);
		}
	}
	return true;
};

// Match the request.respond limits of chat_front.py. A request can stand alone without a question.open item.
export const isInboxQuestion = (line: Record<string, unknown>, agent: string | null): line is QuestionRequest => {
	const respond = line.respond as { free_text?: unknown; decisions?: unknown } | null;
	if (line.type !== 'request.open' || line.v !== 1 || line.kind !== 'question' || line.status !== 'pending' ||
		(line.method !== 'keys' && line.method !== 'hook') ||
		(respond?.free_text !== true && !(line.method === 'hook' && isPiAgent(agent))) ||
		!Array.isArray(respond?.decisions) || !respond.decisions.includes('accept') ||
		!/^[A-Za-z0-9._-]{1,128}$/.test(text(line.id)) || !/^[A-Za-z0-9-]{1,128}$/.test(text(line.session)) ||
		(line.item != null && typeof line.item !== 'string') || utf8Bytes(JSON.stringify(line)) > MAX_FRAME_BYTES ||
		!isQuestionFormSupported(line.questions)) return false;
	const list = line.questions as Question[];
	return list.length <= 4 && list.every((q) => {
		const options = optionsOf(q);
		return options.length <= 4 && options.every((o) => {
			const label = text(o.label);
			return [...label].length <= 256 && !/[\x00-\x1f\x7f-\x9f\ud800-\udfff]/u.test(label);
		});
	});
};

// The `{ item, answers }` fields of a `question.answer` command: `picks[i]` is the index of the picked option of a
// single-select question, or the set of picked indices of a multi-select question.
export const buildQuestionAnswer = (
	item: string,
	questions: readonly Question[],
	picks: readonly (number | Set<number> | null)[]
): { item: string; answers: Answer[] } => {
	const answers = questions.map((q, index) => {
		const opts = optionsOf(q);
		const picked = picks[index];
		const indices = picked instanceof Set ? [...picked].sort((a, b) => a - b) : picked == null ? [] : [picked];
		return { question_index: index, selected: indices.map((place) => text(opts[place]?.label)) };
	});
	return { item, answers };
};

// The name of a question within its pane and session: its item, which the label, the request and the answer all have.
// For a tool call with an ID, the bridge makes the item from that ID, and a replay keeps it (a replay can change the
// turn). A call with no ID has no such name: see unstableItem (inbox.ts). Only a request without an item (a permission)
// has its request ID as its name.
export const questionName = (line: Record<string, unknown>) => text(line.item) || text(line.id);

// One question with one form: the key of the input of the owner.
export const inputKey = (address: string, session: string | null, agent: string | null, line: Record<string, unknown>) =>
	JSON.stringify([address, session, agent, line.type, questionName(line), line.questions,
		line.type === 'request.open' ? (line.respond as QuestionRequest['respond']).free_text : null], (_, value: unknown) =>
		value && typeof value === 'object' && !Array.isArray(value)
			? Object.fromEntries(Object.keys(value).sort().map((key) => [key, (value as Record<string, unknown>)[key]]))
			: value);

// The exact offer: the key of a card, and the check before a send.
export const questionFormKey = (address: string, session: string | null, agent: string | null, line: Record<string, unknown>) =>
	JSON.stringify([inputKey(address, session, agent, line), line.turn, line.id]);

// Only the owner's input survives an absent form. Never restore a grant, callback or send state.
export type AnswerDraft = Pick<CardState, 'picks' | 'typed' | 'address' | 'session' | 'phase'>;

export type CardOptions = {
	drafts?: Map<string, AnswerDraft>;
	request?: QuestionRequest;
	address?: string;
	session?: string | null;
	item?: string;
	unstable?: boolean;
	turn?: unknown;
	threadHref?: string;
	agent?: string | null;
	canSend?: boolean;
	onSend?: ((payload: AnswerPayload, card: CardState) => void) | null;
	remoteMachine?: string;
};

export class CardState {
	readonly list: Question[];
	readonly formKey: string;
	readonly inputKey: string;
	private readonly drafts?: Map<string, AnswerDraft>;
	readonly request?: QuestionRequest;
	readonly typed: string[];
	readonly item: string;
	private readonly unstable: boolean;
	readonly session: string | null;
	readonly address: string;
	readonly turn: unknown;
	readonly agent: string | null;
	readonly threadHref: string;
	readonly interactive: boolean;
	readonly remoteHost: string;
	readonly picks: (number | Set<number> | null)[];
	phase: Phase = 'idle';
	canSendNow: boolean;
	sendLabel = 'Send answer';
	status = '';
	tone: Tone = '';
	// An input event can arrive after Send locks the field. Keep it for correction, not for the sent frame.
	private readonly pendingEdits = new Map<number, string>();
	private readonly onSend: CardOptions['onSend'];
	private readonly listeners = new Set<() => void>();

	constructor(questions: unknown, options: CardOptions = {}) {
		this.list = Array.isArray(questions) ? (questions as Question[]).filter((q) => q && typeof q === 'object') : [];
		this.item = typeof options.item === 'string' ? options.item : '';
		this.unstable = options.unstable === true;
		this.address = options.address ?? '';
		this.session = options.session ?? null;
		this.turn = options.turn ?? null;
		this.agent = options.agent ?? null;
		this.threadHref = options.threadHref ?? '';
		this.onSend = options.onSend ?? null;
		this.remoteHost =
			text(options.remoteMachine).trim() || (this.address.includes('/') ? this.address.split('/', 1)[0] : '');
		this.request = options.request;
		this.formKey = questionFormKey(this.address, this.session, this.agent, this.offer);
		this.inputKey = inputKey(this.address, this.session, this.agent, this.offer);
		this.interactive =
			!this.unstable &&
			(this.request !== undefined || (isClaudeAgent(this.agent) && this.item !== '')) &&
			options.canSend === true &&
			isQuestionFormSupported(this.list) &&
			typeof this.onSend === 'function';
		this.canSendNow = options.canSend === true;
		if (this.interactive && this.session) this.drafts = options.drafts;
		const draft = options.drafts?.get(this.inputKey);
		this.typed = draft?.typed ?? this.list.map(() => '');
		this.picks = draft?.picks ?? this.list.map((q) => (q.multi_select === true ? new Set<number>() : null));
		this.sync();
	}

	subscribe(listener: () => void): () => void {
		this.listeners.add(listener);
		return () => this.listeners.delete(listener);
	}

	private changed(): void {
		for (const listener of this.listeners) listener();
	}

	get offer() {
		return this.request ?? { type: 'question.open' as const, turn: this.turn, item: this.item, questions: this.list };
	}

	get readOnlyNote(): string {
		if (this.remoteHost) return `Answer in the terminal on ${this.remoteHost}`;
		return isPiAgent(this.agent) && !this.unstable
			? 'Read-only on the phone: answer this Pi question on the desktop.'
			: 'Read-only: answer in the terminal.';
	}

	isLocked(): boolean {
		return this.phase === 'sending' || this.phase === 'accepted' || this.phase === 'unconfirmed' || this.phase === 'lost';
	}

	get offersText(): boolean {
		return this.interactive && this.request?.respond.free_text === true;
	}

	setText(index: number, value: string): void {
		if (!this.offersText || !this.canSendNow) return;
		if (this.phase === 'sending') {
			this.pendingEdits.set(index, value);
			return;
		}
		if (this.isLocked()) return;
		this.editText(index, value);
		if (this.phase === 'refused') this.phase = 'idle';
		this.sync();
	}

	private editText(index: number, value: string): void {
		this.typed[index] = value;
		if (value.trim() && !(this.picks[index] instanceof Set)) this.picks[index] = null;
	}

	private customText(index: number): string | null {
		const value = this.typed[index];
		return value.trim() && typeof this.picks[index] !== 'number' ? value : null;
	}

	private answer(): AnswerPayload {
		const { item, answers } = buildQuestionAnswer(this.item, this.list, this.picks);
		if (!this.request) return { type: 'question.answer', item, answers };
		return {
			v: 1, type: 'request.respond', request_id: this.request.id, session: this.request.session, decision: 'accept',
			answers: answers.map((answer, i) => ({ ...answer, custom_text: this.customText(i) }))
		};
	}

	isComplete(): boolean {
		return (
			this.list.length > 0 &&
			this.list.every((q, index) => {
				const picked = this.picks[index];
				return this.customText(index) !== null || (picked instanceof Set ? picked.size > 0 : picked !== null);
			})
		);
	}

	isPicked(qIndex: number, place: number): boolean {
		const picked = this.picks[qIndex];
		return picked instanceof Set ? picked.has(place) : picked === place;
	}

	// True when the card holds a pick or text that is not sent: the hold of the list reload and of the move to the oldest item.
	holdsChoice(): boolean {
		if (!this.interactive) return false;
		if (this.phase === 'sending') return true;
		if (this.phase !== 'idle' && this.phase !== 'refused') return false;
		return this.typed.some(Boolean) || this.picks.some((picked) => (picked instanceof Set ? picked.size > 0 : picked !== null));
	}

	capReason(): string {
		if (!this.interactive) return '';
		if (!this.request && utf8Bytes(this.item) > MAX_ITEM_BYTES) {
			return `Cannot send from the phone: question ID exceeds ${MAX_ITEM_BYTES} bytes. Answer in the terminal.`;
		}
		for (let index = 0; index < this.list.length; index += 1) {
			const value = this.customText(index);
			if (value && ([...value].length > 2000 || /[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]/u.test(value))) {
				return 'The typed answer holds a control character or more than 2000 characters.';
			}
			const opts = optionsOf(this.list[index]);
			const picked = this.picks[index];
			const selected = picked instanceof Set ? [...picked] : picked !== null ? [picked] : [];
			const tooLong = (opt: QuestionOption | undefined) => utf8Bytes(text(opt?.label)) > MAX_LABEL_BYTES;
			if (selected.some((place) => tooLong(opts[place])) || (opts.length > 0 && opts.every(tooLong))) {
				return `Cannot send from the phone: option label exceeds ${MAX_LABEL_BYTES} bytes. Answer in the terminal.`;
			}
		}
		if (this.isComplete()) {
			const probe = JSON.stringify({ ...this.answer(), id: 'x'.repeat(32) });
			if (utf8Bytes(probe) > MAX_FRAME_BYTES) {
				return `Cannot send from the phone: answer exceeds ${MAX_FRAME_BYTES} bytes. Answer in the terminal.`;
			}
		}
		return '';
	}

	optionDisabled(): boolean {
		return this.isLocked() || !this.canSendNow;
	}

	sendDisabled(): boolean {
		return this.optionDisabled() || !this.isComplete() || Boolean(this.capReason());
	}

	private setStatus(words: string, tone: Tone = ''): void {
		this.status = words;
		this.tone = words ? tone : '';
	}

	private sync(): void {
		if (!this.interactive) return;
		if (this.drafts) {
			if (this.holdsChoice()) this.drafts.set(this.inputKey, { typed: this.typed, picks: this.picks, address: this.address, session: this.session, phase: this.phase });
			else this.drafts.delete(this.inputKey);
		}
		if (this.phase === 'idle') {
			const overCap = this.capReason();
			this.setStatus(overCap, overCap ? 'warn' : '');
		}
		this.changed();
	}

	pick(qIndex: number, place: number): void {
		if (!this.interactive || this.optionDisabled()) return;
		const picked = this.picks[qIndex];
		if (picked instanceof Set) {
			if (picked.has(place)) picked.delete(place);
			else picked.add(place);
		} else {
			this.picks[qIndex] = place;
		}
		if (this.phase === 'refused') {
			this.phase = 'idle';
			this.setStatus('');
		}
		this.sync();
	}

	// A tap on Send. The card locks before onSend runs, so a second tap sends nothing.
	send(): boolean {
		if (!this.interactive || this.sendDisabled() || !this.onSend) return false;
		const payload = this.answer();
		this.setSending();
		this.onSend(payload, this);
		return true;
	}

	setCanSend(next: boolean): void {
		this.canSendNow = next === true;
		this.sync();
	}

	setSending(): void {
		if (!this.interactive) return;
		this.phase = 'sending';
		this.sendLabel = 'Sending...';
		this.setStatus('Sending answer...', 'wait');
		this.sync();
	}

	setOutcome(result: string, reason = ''): void {
		if (!this.interactive) return;
		const clean = text(reason).trim();
		if (result === 'accepted') {
			this.phase = 'accepted';
			this.sendLabel = 'Sent';
			this.setStatus('Answer sent.', 'ok');
		} else if (result === 'refused') {
			for (const [index, value] of this.pendingEdits) this.editText(index, value);
			this.phase = 'refused';
			this.sendLabel = 'Send answer';
			this.setStatus(clean ? `Not sent: ${sentence(clean)}` : 'Not sent.', 'bad');
		} else {
			this.phase = 'unconfirmed';
			this.sendLabel = 'Check terminal';
			this.setStatus(`Answer may have gone out${clean ? ` (${clean})` : ''}. Check the terminal before trying again.`, 'warn');
		}
		this.pendingEdits.clear();
		this.sync();
	}

	setLost(): void {
		if (!this.interactive) return;
		this.pendingEdits.clear();
		this.phase = 'lost';
		this.sendLabel = 'Check terminal';
		this.setStatus('Connection ended before a reply. The answer may have gone out: check the terminal.', 'warn');
		this.sync();
	}
}
