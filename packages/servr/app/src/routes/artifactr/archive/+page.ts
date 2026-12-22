import { listArtifactrItems } from '../../../lib/client/artifactr.ts';

import { fromFragment, toFragment } from '../../../lib/artifactr/list.ts';

export async function load({ url }: { url: URL }) {
	const view = fromFragment(location.pathname === url.pathname && location.hash || url.search, true);
	return { first: await listArtifactrItems('archived', toFragment(view)) };
}
