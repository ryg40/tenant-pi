<script lang="ts">
	// The rows of a long main list (above LONG_LIST rows, ArtifactrIndex.svelte): only the rows near the window are in
	// the page. The table has one virtual row for each artifact; the gallery one for each row of cards. The page loads
	// this component, and @tanstack/svelte-virtual with it, only for such a list.
	import { onMount, untrack, type Snippet } from 'svelte';
	import { get } from 'svelte/store';
	import { createWindowVirtualizer } from '@tanstack/svelte-virtual';
	import type { ArtifactrItem } from '../client/artifactr.ts';

	let {
		items,
		gallery,
		list,
		card,
		row
	}: {
		items: readonly ArtifactrItem[];
		gallery: boolean;
		// The .list element of the page: its top and its width.
		list: HTMLElement | undefined;
		card: Snippet<[ArtifactrItem]>;
		row: Snippet<[ArtifactrItem, number, (node: HTMLElement) => void]>;
	} = $props();

	// The cards of the gallery are at least CARD_MIN px wide and CARD_GAP px apart, as the grid of artifactr.css.
	const CARD_MIN = 320;
	const CARD_GAP = 14;
	let listWidth = $state(1000);
	let scrollMargin = $state(0);
	const columns = $derived(gallery ? Math.max(1, Math.floor((listWidth + CARD_GAP) / (CARD_MIN + CARD_GAP))) : 1);
	const rowCount = $derived(gallery ? Math.ceil(items.length / columns) : items.length);

	const virtualizer = createWindowVirtualizer<HTMLElement>({ count: 0, estimateSize: () => 46, overscan: 6 });

	$effect(() => {
		const count = rowCount;
		const grid = gallery;
		const margin = scrollMargin;
		const width = listWidth;
		const cols = columns;
		const keys = items;
		untrack(() => {
			const v = get(virtualizer);
			v.setOptions({
				count,
				scrollMargin: margin,
				estimateSize: () => (grid ? Math.round(((width - (cols - 1) * CARD_GAP) / cols) * 0.625 + 104) : 46),
				getItemKey: (index) => (grid ? `g${cols}-${keys[index * cols]?.slug ?? index}` : (keys[index]?.slug ?? index))
			});
			v.measure();
		});
	});

	const measure = (node: HTMLElement) => {
		get(virtualizer).measureElement(node);
	};

	const virtualRows = $derived($virtualizer.getVirtualItems());
	const padTop = $derived(virtualRows.length ? virtualRows[0].start - scrollMargin : 0);
	const padBottom = $derived(
		virtualRows.length ? $virtualizer.getTotalSize() - (virtualRows[virtualRows.length - 1].end - scrollMargin) : 0
	);

	function place() {
		if (!list) return;
		listWidth = list.clientWidth;
		scrollMargin = Math.round(list.getBoundingClientRect().top + window.scrollY);
	}

	// A change of the rows can move the list (a note or the tools row above it). A smaller move between two calls stays
	// inside the overscan.
	$effect(() => {
		void items.length;
		untrack(place);
	});

	onMount(() => {
		window.addEventListener('resize', place);
		return () => window.removeEventListener('resize', place);
	});
</script>

{#if gallery}
	<div style:padding-top="{padTop}px" style:padding-bottom="{padBottom}px">
		{#each virtualRows as virtualRow (virtualRow.key)}
			<div class="gallery-row" data-index={virtualRow.index} style:--cols={columns} use:measure>
				{#each items.slice(virtualRow.index * columns, virtualRow.index * columns + columns) as item (item.slug)}
					{@render card(item)}
				{/each}
			</div>
		{/each}
	</div>
{:else}
	{#if padTop > 0}
		<tr aria-hidden="true"><td class="spacer" colspan="6" style:height="{padTop}px"></td></tr>
	{/if}
	{#each virtualRows as virtualRow (virtualRow.key)}
		{@const item = items[virtualRow.index]}
		{#if item}
			{@render row(item, virtualRow.index, measure)}
		{/if}
	{/each}
	{#if padBottom > 0}
		<tr aria-hidden="true"><td class="spacer" colspan="6" style:height="{padBottom}px"></td></tr>
	{/if}
{/if}
