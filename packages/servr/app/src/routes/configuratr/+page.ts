import { getConfiguratrInventory } from '../../lib/client/configuratr.ts';

export async function load() {
	return { first: await getConfiguratrInventory() };
}
