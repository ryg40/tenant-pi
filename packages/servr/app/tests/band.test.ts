// The count badges of the Svelte band: the read of /api/v1/band/counts and the badge of each link (+layout.svelte).
import { describe, expect, it } from 'vitest';
import { getBandCounts, sectionBadge } from '../src/lib/client/shell.ts';

const answer = (body: unknown, status = 200): typeof fetch =>
	async () => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('band count badges', () => {
	it('shows a badge with its label for a count, and none for 0 or a failed read', async () => {
		const label = 'three not opened';
		const read = await getBandCounts({
			fetchImpl: answer({ counts: { artifactr: { count: 3, label }, walkr: { count: 0, label: 'none' } } })
		});
		expect(read.ok).toBe(true);
		const counts = read.ok ? read.value : null;
		expect(sectionBadge('artifactr', counts)).toEqual({ count: 3, label });
		expect(sectionBadge('walkr', counts)).toBeNull();

		const failed = await getBandCounts({ fetchImpl: answer({ error: { code: 'X', message: 'x' } }, 500) });
		expect(failed.ok).toBe(false);
		expect(sectionBadge('artifactr', failed.ok ? failed.value : null)).toBeNull();
	});
});
