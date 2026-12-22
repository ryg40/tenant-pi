// The bridge replays a snapshot and then updates individual items. Neither a replay nor
// another tool.end creates a second step. Keep the two halves of each tool separate.
import { text } from './cards.ts';

export type Line = Record<string, unknown>;
export type Item = { id: string; line: Line; end?: Line };
export type Turn = { id: number; user?: Line; notice?: string; items: Map<string, Item> };

export const record = (value: unknown): Line | undefined =>
	value && typeof value === 'object' && !Array.isArray(value) ? value as Line : undefined;
export const measure = (value: unknown): number | null =>
	typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;

export function workOf(turn: Turn) {
	const steps = [...turn.items.values()].filter(({ line }) =>
		line.type === 'thinking' || line.type === 'tool.start' || line.type === 'tool.end');
	let duration: number | null = null;
	for (const { end } of steps) {
		const ms = measure(end?.duration_ms);
		if (ms !== null) duration = (duration ?? 0) + ms;
	}
	return { steps, duration };
}

export class Transcript {
	readonly turns = new Map<number, Turn>();
	readonly requests = new Map<string, Line>();
	state: string;
	kind: string;

	constructor(readonly snapshot: Line) {
		this.state = text(snapshot.state);
		this.kind = text(snapshot.kind);
	}

	read(line: Line) {
		const { type, turn, item, id } = line;
		if (type === 'session.state') {
			this.state = text(line.state);
			this.kind = text(line.kind);
			return;
		}
		if (type === 'request.open' || type === 'request.closed') {
			if (!text(id)) return;
			if (type === 'request.open') this.requests.set(text(id), line);
			else this.requests.delete(text(id));
			return;
		}
		if (typeof turn !== 'number' || !Number.isFinite(turn)) return;
		if (type === 'item.removed') {
			this.turns.get(turn)?.items.delete(text(item));
			return;
		}
		if (type !== 'turn.start' && (!text(item) ||
			!['thinking', 'tool.start', 'tool.end', 'message', 'question.open', 'question.answered'].includes(text(type)))) return;
		const current: Turn = this.turns.get(turn) ?? { id: turn, items: new Map() };
		this.turns.set(turn, current);
		if (type === 'turn.start') {
			current.user = record(line.user);
			current.notice = text(line.notice);
		} else {
			const id = text(item);
			const previous = current.items.get(id);
			if (type === 'tool.end') {
				const start = previous?.line.type === 'tool.start' ? previous.line : line;
				current.items.set(id, { id, line: start, end: line });
			} else current.items.set(id, { id, line });
		}
	}
}
