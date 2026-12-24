// Copy of ../../src/rules.ts for the Claude Code plugin. The plugin is installed by
// copying this directory into Claude Code's plugin cache, so it cannot import the
// TypeScript source. test/shared.test.ts asserts the two blocks stay identical.
export const RULES_VERSION = 3;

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

export function estimateTokensFromText(text) {
	return Math.ceil(text.length / 4);
}
