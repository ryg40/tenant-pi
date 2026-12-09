// The question card of a waiting row: the rules of createQuestionCard in packages/servr/server/web/chat-cards.js, with
// no DOM. QuestionCard.svelte draws a CardState. Claude Code panes with a supported form and can_send=true answer:
// single-select, multi-select and more than one question, one `question.answer` per Send. Pi panes stay read-only with
// a note to answer on the desktop. No "Other" text: the bridge refuses `custom_text` (docs/chat-stream.md).

export type QuestionOption = { label?: unknown; description?: unknown; preview?: unknown };
export type Question = { question?: unknown; header?: unknown; multi_select?: unknown; options?: unknown };
export type Answer = { question_index: number; selected: string[] };
export type AnswerPayload = { item: string; answers: Answer[] };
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

// The `{ item, answers }` fields of a `question.answer` command: `picks[i]` is the index of the picked option of a
// single-select question, or the set of picked indices of a multi-select question.
export const buildQuestionAnswer = (
	item: string,
	questions: readonly Question[],
	picks: readonly (number | Set<number> | null)[]
): AnswerPayload => {
	const answers = questions.map((q, index) => {
		const opts = optionsOf(q);
		const picked = picks[index];
		const indices = picked instanceof Set ? [...picked].sort((a, b) => a - b) : [picked as number];
		return { question_index: index, selected: indices.map((place) => text(opts[place]?.label)) };
	});
	return { item, answers };
};

export type CardOptions = {
	address?: string;
	item?: string;
	turn?: unknown;
	threadHref?: string;
	agent?: string | null;
	canSend?: boolean;
	onSend?: ((payload: AnswerPayload, card: CardState) => void) | null;
	remoteMachine?: string;
};

export class CardState {
	readonly list: Question[];
	readonly item: string;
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
	private readonly onSend: CardOptions['onSend'];
	private readonly listeners = new Set<() => void>();

	constructor(questions: unknown, options: CardOptions = {}) {
		this.list = Array.isArray(questions) ? (questions as Question[]).filter((q) => q && typeof q === 'object') : [];
		this.item = typeof options.item === 'string' ? options.item : '';
		this.address = options.address ?? '';
		this.turn = options.turn ?? null;
		this.agent = options.agent ?? null;
		this.threadHref = options.threadHref ?? '';
		this.onSend = options.onSend ?? null;
		this.remoteHost =
			text(options.remoteMachine).trim() || (this.address.includes('/') ? this.address.split('/', 1)[0] : '');
		this.interactive =
			isClaudeAgent(this.agent) &&
			options.canSend === true &&
			this.item !== '' &&
			isQuestionFormSupported(this.list) &&
			typeof this.onSend === 'function';
		this.canSendNow = options.canSend === true;
		this.picks = this.list.map((q) => (q.multi_select === true ? new Set<number>() : null));
		this.sync();
	}

	subscribe(listener: () => void): () => void {
		this.listeners.add(listener);
		return () => this.listeners.delete(listener);
	}

	private changed(): void {
		for (const listener of this.listeners) listener();
	}

	get readOnlyNote(): string {
		if (this.remoteHost) return `Answer in the terminal on ${this.remoteHost}`;
		return isPiAgent(this.agent)
			? 'Read-only on the phone: answer this Pi question on the desktop.'
			: 'Read-only: answer in the terminal.';
	}

	isLocked(): boolean {
		return this.phase === 'sending' || this.phase === 'accepted' || this.phase === 'unconfirmed' || this.phase === 'lost';
	}

	isComplete(): boolean {
		return (
			this.list.length > 0 &&
			this.list.every((q, index) => {
				const picked = this.picks[index];
				return picked instanceof Set ? picked.size > 0 : picked !== null;
			})
		);
	}

	isPicked(qIndex: number, place: number): boolean {
		const picked = this.picks[qIndex];
		return picked instanceof Set ? picked.has(place) : picked === place;
	}

	// True when the card holds a pick that is not sent: the hold of the list reload and of the move to the oldest item.
	holdsChoice(): boolean {
		if (this.phase === 'sending') return true;
		if (this.phase !== 'idle' && this.phase !== 'refused') return false;
		return this.picks.some((picked) => (picked instanceof Set ? picked.size > 0 : picked !== null));
	}

	capReason(): string {
		if (!this.interactive) return '';
		if (utf8Bytes(this.item) > MAX_ITEM_BYTES) {
			return `Cannot send from the phone: question ID exceeds ${MAX_ITEM_BYTES} bytes. Answer in the terminal.`;
		}
		for (let index = 0; index < this.list.length; index += 1) {
			const opts = optionsOf(this.list[index]);
			const picked = this.picks[index];
			const selected = picked instanceof Set ? [...picked] : picked !== null ? [picked] : [];
			const tooLong = (opt: QuestionOption | undefined) => utf8Bytes(text(opt?.label)) > MAX_LABEL_BYTES;
			if (selected.some((place) => tooLong(opts[place])) || (opts.length > 0 && opts.every(tooLong))) {
				return `Cannot send from the phone: option label exceeds ${MAX_LABEL_BYTES} bytes. Answer in the terminal.`;
			}
		}
		if (this.isComplete()) {
			const payload = buildQuestionAnswer(this.item, this.list, this.picks);
			const probe = JSON.stringify({ type: 'question.answer', id: 'x'.repeat(32), item: payload.item, answers: payload.answers });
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
		return this.isLocked() || !this.canSendNow || !this.isComplete() || Boolean(this.capReason());
	}

	private setStatus(words: string, tone: Tone = ''): void {
		this.status = words;
		this.tone = words ? tone : '';
	}

	private sync(): void {
		if (!this.interactive) return;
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
		const payload = buildQuestionAnswer(this.item, this.list, this.picks);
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
			this.phase = 'refused';
			this.sendLabel = 'Send answer';
			this.setStatus(clean ? `Not sent: ${sentence(clean)}` : 'Not sent.', 'bad');
		} else {
			this.phase = 'unconfirmed';
			this.sendLabel = 'Check terminal';
			this.setStatus(`Answer may have gone out${clean ? ` (${clean})` : ''}. Check the terminal before trying again.`, 'warn');
		}
		this.sync();
	}

	setLost(): void {
		if (!this.interactive) return;
		this.phase = 'lost';
		this.sendLabel = 'Check terminal';
		this.setStatus('Connection ended before a reply. The answer may have gone out: check the terminal.', 'warn');
		this.sync();
	}
}
