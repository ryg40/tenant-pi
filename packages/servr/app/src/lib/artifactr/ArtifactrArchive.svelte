<script lang="ts">
	// The archive of Artifactr: Restore, and Delete with the confirm step of the classic page (web/archive.js). The
	// rows are virtual; the live refresh follows the same poll as the main list.
	import { onMount, untrack } from 'svelte';
	import { get } from 'svelte/store';
	import { createWindowVirtualizer } from '@tanstack/svelte-virtual';
	import { writeArtifact, type ArtifactrAction, type ArtifactrItem, type ArtifactrPage } from '../client/artifactr.ts';
	import { createRowActions, humanSize, localTime } from './list.ts';
	import { createLiveList, pressRow, type LiveSnapshot } from './live.ts';

	let { first }: { first: ArtifactrPage } = $props();

	let snap = $state<LiveSnapshot>(untrack(() => ({ items: [...first.items], counts: first.counts, retention: first.retention, error: null })));
	const live = createLiveList('archived', untrack(() => first), (next) => (snap = next));
	let note = $state<string | null>(null);
	let armed = $state<string | null>(null);

	const actions = createRowActions({
		write: (action, slug) => writeArtifact(action, slug),
		onArmed: (slug) => (armed = slug)
	});

	async function press(item: ArtifactrItem, action: ArtifactrAction) {
		note = null;
		note = (await pressRow(actions, live, item, action))?.message ?? null;
	}

	let listEl: HTMLElement | undefined = $state();
	let scrollMargin = $state(0);
	const virtualizer = createWindowVirtualizer<HTMLElement>({ count: 0, estimateSize: () => 38, overscan: 8 });

	$effect(() => {
		const count = snap.items.length;
		const margin = scrollMargin;
		const keys = snap.items;
		untrack(() => {
			const v = get(virtualizer);
			v.setOptions({ count, scrollMargin: margin, getItemKey: (index) => keys[index]?.slug ?? index });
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
		if (listEl) scrollMargin = Math.round(listEl.getBoundingClientRect().top + window.scrollY);
	}

	$effect(() => {
		void snap.items.length;
		void note;
		untrack(place);
	});

	onMount(() => {
		place();
		const stop = live.start();
		if (first.next !== null) void live.loadRest();
		// A click elsewhere disarms an armed button.
		const onClick = (event: MouseEvent) => {
			if (!(event.target instanceof Element) || !event.target.closest('button.row-action.armed')) actions.disarm();
		};
		window.addEventListener('resize', place);
		document.addEventListener('click', onClick, true);
		return () => {
			stop();
			window.removeEventListener('resize', place);
			document.removeEventListener('click', onClick, true);
		};
	});
</script>

<svelte:head>
	<title>Archive - Artifactr - servr</title>
</svelte:head>

<section class="artifactr">
	<p class="facts"><span>{snap.items.length} archived</span></p>
	<p><a href="/artifactr">Back to artifactr</a></p>
	{#if note}
		<p class="note" role="status">{note}</p>
	{/if}
	{#if snap.error}
		<p class="note" role="status">The list did not load in full: {snap.error.message}</p>
	{/if}
	{#if !snap.items.length}
		<p class="empty">No artifact is archived.</p>
	{/if}

	<div class="list" bind:this={listEl} hidden={!snap.items.length}>
		<table>
			<thead>
				<tr>
					<th scope="col">Title</th>
					<th scope="col">File</th>
					<th scope="col">Repo</th>
					<th scope="col">Created</th>
					<th scope="col">Size</th>
					<th scope="col">Action</th>
				</tr>
			</thead>
			<tbody>
				{#if padTop > 0}
					<tr aria-hidden="true"><td class="spacer" colspan="6" style:height="{padTop}px"></td></tr>
				{/if}
				{#each virtualRows as row (row.key)}
					{@const item = snap.items[row.index]}
					{#if item}
						<tr data-slug={item.slug} data-index={row.index} use:measure>
							<td><a href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload>{item.title}</a></td>
							<td>{item.file}</td>
							<td>{item.repo || 'none'}</td>
							<td><time datetime={item.created} title="{item.created} (UTC)">{localTime(item.created)}</time></td>
							<td>{humanSize(item.size)}</td>
							<td>
								<button type="button" class="row-action" onclick={() => press(item, 'restore')}>Restore</button>
								<button
									type="button"
									class="row-action danger"
									class:armed={armed === item.slug}
									onclick={() => press(item, 'delete')}>{armed === item.slug ? 'Confirm delete' : 'Delete'}</button
								>
							</td>
						</tr>
					{/if}
				{/each}
				{#if padBottom > 0}
					<tr aria-hidden="true"><td class="spacer" colspan="6" style:height="{padBottom}px"></td></tr>
				{/if}
			</tbody>
		</table>
	</div>
</section>
