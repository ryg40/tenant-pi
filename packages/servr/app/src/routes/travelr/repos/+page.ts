import { getTravelrSummary } from '../../../lib/client/travelr.ts';

export async function load() {
	return { summary: await getTravelrSummary() };
}
