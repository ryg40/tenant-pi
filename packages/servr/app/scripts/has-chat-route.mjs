// Build-time check for the optional Chatr route: shared by Vite, Vitest and the nav-band test.
import { existsSync } from 'node:fs';

export function hasChatRoute(appRoot = new URL('..', import.meta.url)) {
	return existsSync(new URL('src/routes/chat/+page.svelte', appRoot));
}
