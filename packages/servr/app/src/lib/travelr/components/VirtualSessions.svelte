<script lang="ts">
	import { untrack } from 'svelte';
	import { get } from 'svelte/store';
	import { createVirtualizer } from '@tanstack/svelte-virtual';
	import type { TravelrInitiative, TravelrSession } from '../../client/travelr.ts';
	import SessionRow from './SessionRow.svelte';

	let { items, previous, initiativeFor, inspect }: {
		items: readonly TravelrSession[];
		previous: TravelrSession;
		initiativeFor: (session: TravelrSession) => TravelrInitiative | null;
		inspect: (id: string) => void;
	} = $props();
	let scrollEl: HTMLDivElement | undefined = $state();

	const virtualizer = createVirtualizer<HTMLDivElement, HTMLLIElement>({
		count: 0,
		getScrollElement: () => scrollEl ?? null,
		estimateSize: () => 84,
		overscan: 6
	});

	const measureRow = (node: HTMLLIElement | null) => {
		get(virtualizer).measureElement(node);
	};

	$effect(() => {
		const count = items.length;
		const el = scrollEl ?? null;
		untrack(() => {
			get(virtualizer).setOptions({
				count,
				getScrollElement: () => el
			});
		});
	});
</script>

{#if items.length <= 30}
	<ol class="session-list">
		{#each items as session, i (session.sessionKey + session.endedAt)}
			<SessionRow {session} previous={items[i - 1] ?? previous} initiative={initiativeFor(session)} {inspect} />
		{/each}
	</ol>
{:else}
	{@const rows = $virtualizer.getVirtualItems()}
	<div class="virtual-scroll" bind:this={scrollEl}>
		<!-- Keep the measured range in normal flow. SVG spacers need no inline styles. -->
		<svg width="1" height={rows[0]?.start ?? 0} aria-hidden="true"></svg>
		<ol class="session-list" start={(rows[0]?.index ?? 0) + 1}>
			{#each rows as row (row.key)}
				<SessionRow
					session={items[row.index]} previous={items[row.index - 1] ?? previous}
					initiative={initiativeFor(items[row.index])} {inspect}
					virtualIndex={row.index} measure={measureRow}
				/>
			{/each}
		</ol>
		<svg width="1" height={Math.max(0, $virtualizer.getTotalSize() - (rows.at(-1)?.end ?? 0))} aria-hidden="true"></svg>
	</div>
{/if}
