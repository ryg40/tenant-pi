import type { Result } from '../../lib/client/http.ts';
import { loadInbox } from '../../lib/client/chat.ts';
import type { Session } from '../../lib/client/shell.ts';

export async function load({ parent }: { parent: () => Promise<{ session: Result<Session> }> }) {
	const { session } = await parent();
	return { first: await loadInbox(session) };
}
