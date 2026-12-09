<script lang="ts">
	import { untrack } from 'svelte';
	import { get } from 'svelte/store';
	import { createVirtualizer } from '@tanstack/svelte-virtual';
	import type { TravelrSession } from '../../client/travelr.ts';
	import SessionRow from './SessionRow.svelte';

	let { items }: { items: readonly TravelrSession[] } = $props();
	let scrollEl: HTMLDivElement | undefined = $state();

	const virtualizer = createVirtualizer<HTMLDivElement, HTMLLIElement>({
		count: 0,
		getScrollElement: () => scrollEl ?? null,
		estimateSize: () => 34,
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
		{#each items as session (session.sessionKey + session.endedAt)}
			<SessionRow {session} />
		{/each}
	</ol>
{:else}
	<div class="virtual-scroll" bind:this={scrollEl}>
		<ol class="session-list virtual-inner" style:height={`${$virtualizer.getTotalSize()}px`}>
			{#each $virtualizer.getVirtualItems() as row (row.key)}
				{@const session = items[row.index]}
				{#if session}
					<SessionRow {session} virtualIndex={row.index} virtualStart={row.start} measure={measureRow} />
				{/if}
			{/each}
		</ol>
	</div>
{/if}
