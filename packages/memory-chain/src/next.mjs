// The last line of a memory search result: what the model does next. The Pi tool (`withNext` in `find.mjs`)
// and the MCP server of Claude Code (`scripts/mcp-server.mjs`) both build it here, so the two texts cannot drift.
// The line depends on the result: excerpts, only pointers, or no hit with or without a failed store.
// The text is fixed; no part of it comes from a hit.

/**
 * @param {{excerpts: number, pointers: number, failed: boolean}} counts the excerpts, the pointers, and whether a store failed, was late or was cut (a store that is absent on this host counts as failed: the reasons cannot tell the two apart)
 * @param {string} readHint how to read one hit in full in this harness, for example "a ~/ path with read"
 */
export function nextStep({ excerpts, pointers, failed }, readHint) {
	const steps = [];
	if (excerpts) steps.push("Answer from the excerpts.");
	else if (pointers) steps.push("No excerpt: read the pointer whose title fits the question.");
	else if (failed) steps.push("No hit, and a store was not available or was cut: if you have not searched one more time yet, search one more time with other words; then say that the memory search is not complete (that is not 'nothing known').");
	else steps.push("No hit: if you have not searched one more time yet, search one more time with other words; then say that the memory holds no answer.");
	if (excerpts || pointers) steps.push(`To read a hit in full: ${readHint}.`);
	if (failed && (excerpts || pointers)) steps.push("A store was not available or was cut: say so; that is not 'nothing known'.");
	return steps.join(" ");
}
