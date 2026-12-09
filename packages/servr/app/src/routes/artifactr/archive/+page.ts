import { listArtifactrItems } from '../../../lib/client/artifactr.ts';

export async function load() {
	return { first: await listArtifactrItems('archived') };
}
