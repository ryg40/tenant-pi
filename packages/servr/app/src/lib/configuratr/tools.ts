// Pi's settings manager starts with the plain names, then applies +name and -name in file order. Only a missing key
// or a nonempty list of modifiers starts with the defaults. The CLI rule against mixing the two does not apply here.

// PI_TOOLS of server/configuratr_page.py. The inventory answer does not send the list.
export const PI_TOOLS: readonly string[] = [
	'read', 'bash', 'powershell', 'edit', 'write', 'grep', 'find', 'ls', 'codemode', 'tool_search'
];
const PI_DEFAULTS: readonly string[] = ['read', 'bash', 'edit', 'write'];

type Held = readonly string[] | null;
const modifier = (item: string) => /^[+-]/.test(item);
const fromDefaults = (held: Held) => held === null || (held.length > 0 && held.every(modifier));

// An extension can register a tool outside PI_TOOLS. Show it once, without the modifier.
export function toolOptions(held: Held): string[] {
	const names = (held ?? []).map((item) => (modifier(item) ? item.slice(1) : item));
	return [...new Set([...PI_TOOLS, ...names])];
}

// The server accepts an extension only as an exact item already in the file. -name alone cannot enable it.
export function canEnableTool(held: Held, name: string): boolean {
	return PI_TOOLS.includes(name) || (held !== null && (held.includes(name) || held.includes('+' + name)));
}

// Pi removes one occurrence at a time, even if the file holds a plain name twice.
export function toolsOn(held: Held): string[] {
	const items = held ?? [];
	const on = fromDefaults(held) ? [...PI_DEFAULTS] : items.filter((item) => !modifier(item));
	for (const item of items) {
		const name = item.slice(1);
		const index = on.indexOf(name);
		if (item[0] === '+' && name && index === -1) on.push(name);
		if (item[0] === '-' && index !== -1) on.splice(index, 1);
	}
	return toolOptions(held).filter((name) => on.includes(name));
}

export function toolsList(held: Held, on: readonly string[]): string[] {
	const items = [...new Set(held)];
	// Flatten a mixed list to plain names. Leaving only +grep after removing read would also enable all defaults.
	// Keep a signed extension name if that is the only spelling the server accepts from this file.
	if (!fromDefaults(held)) {
		const plain = items.filter((item) => !modifier(item) && on.includes(item));
		const rest = on.filter((name) => !plain.includes(name)).map((name) => (PI_TOOLS.includes(name) ? name : '+' + name));
		if (plain.length || rest.some((item) => !modifier(item))) return [...plain, ...rest];
	}
	// A selection with no tools needs explicit removals: the server refuses an empty array.
	const kept = items.filter((item) => modifier(item) && on.includes(item.slice(1)) === (item[0] === '+'));
	const named = kept.map((item) => item.slice(1));
	const added = [...new Set([...PI_DEFAULTS, ...on])]
		.filter((name) => !named.includes(name) && on.includes(name) !== PI_DEFAULTS.includes(name))
		.map((name) => (on.includes(name) ? '+' : '-') + name);
	return kept.length + added.length ? [...kept, ...added] : [...on];
}
