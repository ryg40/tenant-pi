import { getTravelrInitiative } from '../../../../lib/client/travelr.ts';

export async function load({ params }: { params: { id: string } }) {
	return { id: params.id, tree: await getTravelrInitiative(params.id) };
}
