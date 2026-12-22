import { getTravelrRepo, listTravelrProposals } from '../../../../lib/client/travelr.ts';

export async function load({ params }: { params: { name: string } }) {
	const [card, proposals] = await Promise.all([getTravelrRepo(params.name), listTravelrProposals()]);
	return { name: params.name, card, proposals };
}
