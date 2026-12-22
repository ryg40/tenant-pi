/**
 * The notes of typed texts in the duty book. Each text that the owner types to a coordinator, and each answer in a
 * question dialog, goes to `duty.py word` of the herdr skill, which leaves out the messages of other agents, checks the
 * coordinator record and writes one note for each text. No handler waits for the write or returns a value: the input goes
 * on unchanged. A word that is not written gives one warning. A dialog that the owner cancels gives no word: its result
 * still holds the drafts. Pi gives no `input` event for an extension command such
 * as /goal, and its source is not `interactive` for a message of an extension or a schedule.
 */
import { spawn } from "node:child_process";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const QUESTION_TOOL = "ask_user_question";
/** An answer of the question tool. A multiple choice has its choices in `selected`, and beside them an own text in `answer`. */
interface Answer { question?: unknown; answer?: unknown; selected?: unknown; notes?: unknown }

/** `script`: the path of duty.py, "" when a coordinator pane has none, or undefined for a pane that writes no words. */
export function recordWords(pi: ExtensionAPI, script: () => string | undefined): void {
	function write(input: { text: string } | { answers: Answer[] }, ctx: ExtensionContext) {
		const at = Date.now() / 1000; // the order of the notes: a later input can have the faster script
		const path = script();
		if (path === undefined || ctx.mode !== "tui") return;
		const lost = (why: string) => {
			try { ctx.ui.notify(`Duty book: ${why}`, "warning"); } catch { /* a stale context */ }
		};
		if (!path) return lost("no duty.py of the herdr skill. The typed text is not in the book.");
		const file = ctx.sessionManager?.getSessionFile?.();
		let errors = "";
		// A session of its own and no wait: the write outlives this session and never holds the input. JSON shows a cut input.
		const child = spawn("python3", [path, "word", "--hook", "pi", "--parent", String(process.pid), "--at", String(at)], { detached: true, stdio: ["pipe", "ignore", "pipe"] });
		child.on("error", error => lost(`${error.message}. The typed text is not in the book.`));
		child.stderr.setEncoding("utf8").on("data", (chunk: string) => { errors += chunk; });
		child.on("close", code => { if (code !== 0) lost(errors.trim().split("\n").at(-1) || `duty.py ended with exit ${code}`); });
		child.stdin.on("error", () => { /* a pane with no coordinator record ends before it reads the text */ });
		child.stdin.end(JSON.stringify({ ...input, transcript: file }));
		child.unref();
		(child.stderr as unknown as { unref?: () => void }).unref?.(); // the end of Pi does not wait for the script
	}
	pi.on("input", (event, ctx) => {
		if (event.source === "interactive" && event.text.trim()) write({ text: event.text }, ctx);
	});
	pi.on("tool_execution_end", (event, ctx) => {
		if (event.toolName !== QUESTION_TOOL || event.isError) return;
		const details = (event.result as { details?: { answers?: Answer[]; cancelled?: unknown; globalNote?: unknown } } | undefined)?.details;
		if (!details || details.cancelled) return;
		const answers: Answer[] = (Array.isArray(details.answers) ? details.answers : [])
			.map(({ question, answer, selected, notes }) => ({ question, answer, selected, notes }));
		if (details.globalNote) answers.push({ question: "(the whole dialog)", answer: undefined, notes: details.globalNote });
		if (answers.length) write({ answers }, ctx);
	});
}
