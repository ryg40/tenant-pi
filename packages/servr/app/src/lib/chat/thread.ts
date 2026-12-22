// One controller per pane, retained in memory only while /chat is open. Only the
// selected controller can send. A previous pane may still be waiting for its receipt.
import { CardState, isInboxQuestion, isClaudeAgent, isPiAgent, questionFormKey, questionName, text, utf8Bytes, MAX_FRAME_BYTES, type AnswerDraft, type AnswerPayload } from './cards.ts';
import { canAnswerCard, matchesQuestion, unsentLabel, unsentOf, unstableItem, type Unsent } from './inbox.ts';
import { fatal, sentKey, SEND_ANSWER_TIMEOUT_MS, validOffer, type OpenSocket, type SocketLike } from './sockets.ts';
import { measure, record, Transcript, type Line } from './transcript.ts';

type Decision = 'accept' | 'decline';
type Command = AnswerPayload | { type: 'prompt.send'; text: string } | { type: 'turn.stop' }
	| { v: 1; type: 'request.respond'; request_id: string; session: string; decision: Decision };
type Pending = { id: string; session: string; command: Command; offer?: Line; card?: CardState; timer: ReturnType<typeof setTimeout> };
type Refusal = { line: Line; reason: string };
// A refused decision keeps the refusal that its buttons show: the composer hides the receipt only while they show it.
type Receipt = { result: 'accepted' | 'refused' | 'uncertain'; reason?: string; beside?: Refusal };
type Options = {
	open: OpenSocket;
	allowAnswers: () => boolean;
	waiting?: () => boolean;
	sentRequests?: Set<string>;
	changed: () => void;
};

export class Thread {
	private socket: SocketLike | null = null;
	private building: Transcript | null = null;
	private pending: Pending | null = null;
	private awaiting = false;
	private commandBytes = 65536;
	private retryTimer?: ReturnType<typeof setTimeout>;
	private readyTimer?: ReturnType<typeof setTimeout>;
	private delay = 1000;
	private canSend = false;
	private session = '';
	private readonly saved = new Map<string, CardState>();
	private readonly sent: Set<string>;
	// The messages that the composer does not show, by session.
	private readonly drafts = new Map<string, string>();
	private readonly answerDrafts = new Map<string, AnswerDraft>();
	private readonly receipts = new Map<string, Receipt>();
	// The reason of each refused Allow or Deny, by the key of its request (sentKey), with the request line that it
	// refused. A new decision clears it, and so does a close or a new open of the request (syncCards): a request can go
	// and come back with the same ID.
	private readonly refusals = new Map<string, Refusal>();
	private heldAtClose = false;
	private noSession = false;
	private current = new Map<CardState, Line>();
	shown: Transcript | null = null;
	agent = '';
	reason = '';
	draft = '';
	problem = '';
	notice = '';
	// servr ended the socket because the session of the page ended. The page offers a new load of /chat: the server
	// sends that load to its login where the host has one, and the serve host of tailscale serve can have none.
	ended = false;
	rtt: number | null = null;
	cards: CardState[] = [];
	requests: Line[] = [];

	constructor(readonly address: string, private options: Options) {
		this.sent = options.sentRequests ?? new Set();
	}

	get ready() { return !!this.shown && !this.awaiting && !this.noSession && this.socket?.readyState === 1; }
	get writable() { return this.ready && this.canSend; }
	get busy() { return this.pending !== null; }
	get receipt() { return this.receipts.get(this.session); }
	get status() {
		if (this.pending?.session === this.session) return 'Sending…';
		const receipt = this.receipt;
		if (!receipt) return '';
		if (receipt.result === 'accepted') return 'Sent.';
		if (receipt.result === 'refused') {
			const beside = receipt.beside;
			if (beside && this.canDecide(beside.line) && this.refusals.get(sentKey(this.address, this.session, beside.line)) === beside) return '';
			return receipt.reason ? 'Not sent: ' + receipt.reason : 'Not sent.';
		}
		return 'Delivery uncertain. Check the terminal before trying again.';
	}
	get unsent(): Unsent[] {
		const messages = [...this.drafts].filter(([, words]) => words.trim()).map(([session, words]): Unsent =>
			({ label: unsentLabel('Message draft', session), words, forget: () => this.drafts.delete(session) }));
		return [...unsentOf(this.answerDrafts, this.address, this.cards), ...messages].map((text) => ({ ...text, forget: () => {
			text.forget();
			// A disabled card in `saved` still holds the text, and a later grant would save it again. Drop that card,
			// but keep the lock of an answer on its way (`sent`): a new card of the question starts empty and stays locked.
			if (text.key) {
				for (const [form, card] of this.saved) if (card.inputKey === text.key && !card.isLocked()) this.saved.delete(form);
			}
			this.heldAtClose = false;
			this.options.changed();
		} }));
	}
	get waiting() { return this.options.waiting?.() === true; }
	get held() {
		return this.busy || !!this.draft || !!this.unsent.length || (this.options.allowAnswers()
			&& (this.shown ? this.cards.some((card) => card.holdsChoice()) : this.heldAtClose));
	}

	connect() {
		this.disconnect();
		this.problem = '';
		this.notice = '';
		this.noSession = false;
		this.ended = false;
		this.agent = '';
		this.reason = '';
		this.commandBytes = 65536;
		this.rtt = null;
		this.awaiting = true;
		this.options.changed();
		let socket: SocketLike;
		try {
			socket = this.options.open('/chat/ws/' + this.address);
		} catch {
			this.failed('Cannot open the conversation.');
			return;
		}
		this.socket = socket;
		this.waitForSnapshot();
		socket.addEventListener('message', ({ data }) => {
			if (socket !== this.socket) return;
			let line;
			try { line = record(JSON.parse(String(data))); } catch { return; }
			if (line) this.read(line);
		});
		const lost = () => {
			if (socket === this.socket) this.failed('The connection ended. Retrying…', true);
		};
		socket.addEventListener('error', lost);
		socket.addEventListener('close', lost);
	}

	private waitForSnapshot() {
		clearTimeout(this.readyTimer);
		this.readyTimer = setTimeout(() => this.failed('The session did not load.'), 15000);
	}

	disconnect() {
		clearTimeout(this.readyTimer);
		clearTimeout(this.retryTimer);
		const old = this.socket;
		this.socket = null;
		this.canSend = false;
		this.finish();
		this.dropView();
		// Controls belong to a connection. Drafts and question evidence belong to the page.
		this.saved.clear();
		old?.close(1000);
	}

	private dropView() {
		if (this.shown) this.heldAtClose = this.cards.some((card) => card.holdsChoice());
		if (this.draft) this.drafts.set(this.session, this.draft);
		this.draft = '';
		this.building = null;
		this.shown = null;
		this.cards = [];
		this.requests = [];
		this.current.clear();
		for (const card of this.saved.values()) card.setCanSend(false);
	}

	private failed(reason: string, retry = false) {
		this.disconnect();
		this.problem = reason;
		if (retry) {
			this.retryTimer = setTimeout(() => this.connect(), this.delay);
			this.delay = Math.min(this.delay * 2, 30000);
		}
		this.options.changed();
	}

	private clearSession() {
		this.session = '';
		this.heldAtClose = false;
	}

	private read(line: Line) {
		const type = line.type;
		if (type === 'servr.hello') {
			this.commandBytes = measure(record(line.limits)?.command_bytes) ?? this.commandBytes;
		} else if (type === 'hello') {
			if (!validOffer(line, this.address, this.session)) return this.failed('The bridge returned another pane.');
			this.agent = text(line.agent);
			this.reason = text(line.read_only_reason);
			this.canSend = line.can_send === true;
		} else if (type === 'servr.rtt') {
			this.rtt = measure(line.ms);
		} else if (type === 'command.result') {
			if (this.pending && line.id === this.pending.id) this.finish(line);
		} else if (type === 'servr.error') {
			this.finish({ result: 'refused', reason: 'Servr refused the command.' });
		} else if (fatal(line)) {
			this.ended = line.reason === 'session_end';
			return this.failed(this.ended ? 'The session of this page ended.' : text(line.text) || text(line.reason) || 'The bridge stopped.');
		} else if (type === 'error') {
			this.notice = text(line.text) || 'The bridge could not read the session.';
			if (line.code === 'no_session') this.noSession = true;
		} else if (type === 'session.changed' || type === 'session.snapshot') {
			this.awaiting = true;
			this.dropView();
			const session = text(line.session);
			if (type === 'session.changed' || session !== this.session) this.clearSession();
			if (type === 'session.snapshot') {
				// A bridge with no record may send a null, read-only snapshot.
				if (!session && line.session !== null) return this.failed('The snapshot has no session ID.');
				this.noSession = !session;
				this.session = session;
				this.building = new Transcript(line);
			}
			this.waitForSnapshot();
		} else if (type === 'session.ready') {
			if (!this.building) return;
			if (!validOffer(line, this.address, this.session || null)) return this.failed('The session changed while loading.');
			clearTimeout(this.readyTimer);
			this.awaiting = false;
			if (!this.noSession) {
				this.notice = '';
				this.draft = this.drafts.get(this.session) ?? '';
				this.drafts.delete(this.session);
			}
			this.shown = this.building;
			this.building = null;
			this.delay = 1000;
		} else {
			const transcript = this.building ?? this.shown;
			if (!transcript) return;
			if (line.session != null && line.session !== this.session && type !== 'request.open') return;
			transcript.read(line);
			if (this.building) return;
		}
		if (this.shown && type !== 'servr.rtt') this.syncCards();
		this.options.changed();
	}

	private blocked(line: Line) {
		return this.sent.has(sentKey(this.address, this.session, line));
	}

	// One card for each question: its request if the page can answer one, else its label. A card survives a
	// reconnect only for the same session, request, item and ordered form.
	syncCards() {
		const data = this.shown;
		if (!data) return;
		const previous = this.current;
		const offers = new Map<string, Line>();
		const add = (line: Line) => {
			const name = questionName(line);
			if (!offers.has(name)) offers.set(name, line);
		};
		this.requests = [];
		for (const [key, { line }] of this.refusals) {
			if (data.requests.get(text(line.id)) !== line) this.refusals.delete(key);
		}
		for (const line of data.requests.values()) {
			if (line.kind === 'question') {
				if (matchesQuestion(line, this.session) && validOffer(line, this.address, this.session)
					&& isInboxQuestion(line, this.agent)) add(line);
			} else if ((line.kind === 'permission' || line.kind === 'auth') && line.session === this.session) {
				this.requests.push(line);
			}
		}
		for (const turn of data.turns.values()) {
			for (const { line } of turn.items.values()) {
				if (line.type === 'question.open' && matchesQuestion(line, this.session)) add(line);
				// The answer comes one line before the end of its request.
				else if (line.type === 'question.answered') offers.delete(questionName(line));
			}
		}
		this.current = new Map();
		this.cards = [];
		const active = new Set<string>();
		for (const line of offers.values()) {
			const key = questionFormKey(this.address, this.session, this.agent, line);
			active.add(key);
			let card = this.saved.get(key);
			// Only the card that sent the answer keeps its controls, to show the result.
			const original = card?.isLocked() && previous.get(card) === line;
			const allowed = this.canAnswer(line) && (!this.blocked(line) || !!original);
			if (!allowed) card?.setCanSend(false);
			if (!card || !allowed) {
				card = new CardState(line.questions, {
					address: this.address, item: text(line.item), unstable: unstableItem(line), turn: line.turn,
					agent: this.agent, session: this.session,
					request: isInboxQuestion(line, this.agent) ? line : undefined, canSend: allowed,
					drafts: this.answerDrafts,
					onSend: (payload, source) => {
						const offer = this.current.get(source);
						if (offer && this.canAnswer(offer)) this.send(payload, offer, source);
						else source.setOutcome('refused', 'the question changed');
					}
				});
				if (allowed) this.saved.set(key, card);
			}
			if (card.canSendNow !== allowed) card.setCanSend(allowed);
			this.current.set(card, line);
			this.cards.push(card);
		}
		for (const [key, card] of this.saved) {
			if (!active.has(key)) {
				card.setCanSend(false);
				this.saved.delete(key);
			}
		}
	}

	private canAnswer(line: Line) {
		if (unstableItem(line) || !this.ready || !this.options.allowAnswers()) return false;
		if (line.type === 'question.open') return this.writable && isClaudeAgent(this.agent);
		return (isClaudeAgent(this.agent) || isPiAgent(this.agent)) && validOffer(line, this.address, this.session)
			&& isInboxQuestion(line, this.agent) && canAnswerCard({
				ok: true, agent: this.agent, reason: this.reason, canSend: this.writable,
				session: this.session, state: this.shown!.state, kind: this.shown!.kind, question: line
			}, this.address);
	}

	canDecide(line: Line) {
		const choices = record(line.respond)?.decisions;
		return this.writable && this.options.allowAnswers() && this.shown?.requests.get(text(line.id)) === line
			&& validOffer(line, this.address, this.session) && line.kind === 'permission' && line.method === 'hook'
			&& line.status === 'pending' && line.arg_truncated === false && Array.isArray(choices)
			&& choices.includes('accept') && choices.includes('decline') && !this.blocked(line);
	}

	// The reason of the last refused decision of this request, or ''.
	refusal(line: Line) {
		return this.refusals.get(sentKey(this.address, this.session, line))?.reason ?? '';
	}

	decide(line: Line, decision: Decision) {
		if (!this.canDecide(line) || this.busy || this.waiting) return;
		this.refusals.delete(sentKey(this.address, this.session, line));
		this.send({ type: 'request.respond', v: 1, request_id: text(line.id), session: this.session, decision }, line);
	}

	edit(value: string) {
		this.draft = value;
		this.options.changed();
	}

	prompt() {
		if (this.writable && this.draft.trim()) this.send({ type: 'prompt.send', text: this.draft });
	}

	stop() {
		if (this.writable && this.shown?.state === 'working') this.send({ type: 'turn.stop' });
	}

	private send(command: Command, offer?: Line, card?: CardState) {
		if (offer && this.blocked(offer)) {
			card?.setOutcome('refused', 'another answer to this question is on its way');
			return;
		}
		if (this.busy || this.waiting || !this.ready || !this.socket) {
			card?.setOutcome('refused', 'another command is pending or the connection ended');
			return;
		}
		const id = Array.from(crypto.getRandomValues(new Uint32Array(3)), (n) => n.toString(36)).join('-');
		const frame = JSON.stringify({ ...command, id });
		const limit = command.type === 'request.respond' || card ? Math.min(MAX_FRAME_BYTES, this.commandBytes) : this.commandBytes;
		if (utf8Bytes(frame) > limit) {
			this.receipts.set(this.session, { result: 'refused', reason: 'the command is too long.' });
			card?.setOutcome('refused', 'the answer is too long');
		} else {
			this.receipts.delete(this.session);
			if (offer) this.sent.add(sentKey(this.address, this.session, offer));
			this.pending = { id, session: this.session, command, card, offer, timer: setTimeout(() => {
				this.finish();
				this.options.changed();
			}, SEND_ANSWER_TIMEOUT_MS) };
			try { this.socket.send(frame); } catch { this.finish(); }
		}
		this.options.changed();
	}

	private finish(line?: Line) {
		const pending = this.pending;
		if (!pending) return;
		clearTimeout(pending.timer);
		this.pending = null;
		const { command, card, session } = pending;
		const result = text(line?.result);
		const reason = text(line?.reason);
		// Only a refusal releases the lock of an answer or a decision: nothing of it went out.
		let beside: Refusal | undefined;
		if (result === 'refused' && pending.offer) {
			const key = sentKey(this.address, session, pending.offer);
			this.sent.delete(key);
			// A refused decision shows its reason beside its buttons too. The receipt keeps it for the time when the
			// buttons go, show no reason (an expired offer, answers turned off) or come back from a replay without it.
			if (command.type === 'request.respond' && !card && this.requests.includes(pending.offer)) {
				beside = { line: pending.offer, reason: reason || 'the bridge refused the decision' };
				this.refusals.set(key, beside);
			}
		}
		this.receipts.set(session, { result: result === 'accepted' || result === 'refused' ? result : 'uncertain', reason, beside });
		if (line) card?.setOutcome(result, reason);
		else card?.setLost();
		// A receipt can arrive between session.changed and the next session.ready.
		if (result === 'accepted' && command.type === 'prompt.send') {
			if (this.drafts.get(session) === command.text) this.drafts.delete(session);
			if (session === this.session && this.draft === command.text) this.draft = '';
		}
	}
}
