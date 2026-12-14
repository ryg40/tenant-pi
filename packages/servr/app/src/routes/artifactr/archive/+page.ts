import { listArtifactrItems } from '../../../lib/client/artifactr.ts';

export async function load({ url }: { url: URL }) {
	const page = Number(url.searchParams.get('page'));
	return { first: await listArtifactrItems('archived', page > 1 ? 'page=' + page : '') };
}
