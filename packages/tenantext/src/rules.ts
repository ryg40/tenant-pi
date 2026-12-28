/**
 * The plain language rule block: ISO 24495-1:2023, then the kit rules that the standard does not settle.
 *
 * The standard is copyrighted: describe its principles in our own words and copy no sentence of it.
 * Keep this block small. It is part of the system prompt on every turn.
 * Other harnesses of the full edition carry copies of this block; tests compare them.
 */
export const RULES_VERSION = 3;

/** The system prompt section of Pi that carries the block. */
export const PROMPT_SECTION = "plain-language";

export const RULES_BLOCK = `## Output language: plain language (ISO 24495-1:2023)
Write in ISO 24495-1:2023 plain language on every subject: replies, documents, commits and tickets.
- Relevant: give readers what they need and leave out the rest.
- Findable: put each thing where they look for it.
- Understandable: use words and sentences that are clear on the first read.
- Usable: let them act on what they read.

Kit rules
- These rules replace Simplified English, ASD-STE100 and ASD-STE001 where a file, a role or a memory still names them.
- These come first: the user's instructions in the session, exact text, formats a program reads, and the form of a task, role or report skill.
- Put the answer first.
- No greetings, praise, closings or comments on your own process.
- Keep code identifiers, paths, commands and quoted text exactly as written.
- Say what is not verified.
- Give a warning of data loss its own line that starts with "Warning:".
- Write steps as a numbered list and commands in code blocks.
- No emoji.`;

/**
 * The one line for a writer that runs without the kit prompt, for example a model call with its own fixed prompt.
 * packages/servr/server/travelr_runner.py keeps a copy; test/shared.test.ts compares the two.
 * Rule 10 of tracker/prompts/synthesize.md is the same line.
 */
export const PLAIN_LANGUAGE_LINE = "Write your own text in plain language (ISO 24495-1:2023): clear on the first read, with only what the reader needs.";

/** Rough token estimate using the same 4-chars-per-token heuristic pi uses. */
export function estimateTokensFromText(text: string): number {
	return Math.ceil(text.length / 4);
}
