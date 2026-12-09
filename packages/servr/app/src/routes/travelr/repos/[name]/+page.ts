import { getTravelrRepo } from '../../../../lib/client/travelr.ts';

export async function load({ params }: { params: { name: string } }) {
	return { name: params.name, card: await getTravelrRepo(params.name) };
}
