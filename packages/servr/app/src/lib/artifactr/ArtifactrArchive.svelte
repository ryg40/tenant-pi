<script lang="ts">
	// The archive uses the same one-page refresh as the main list.
	import { replaceState } from '$app/navigation';
	import Pager from './Pager.svelte';
	import { getContext, onMount, untrack } from 'svelte';
	import { writeArtifact, type ArtifactrAction, type ArtifactrItem, type ArtifactrPage } from '../client/artifactr.ts';
	import { BAND_COUNTS_CONTEXT, type BandContext } from '../client/shell.ts';
	import { createRowActions, humanSize, localTime } from './list.ts';
	import { createLiveList, pressRow, type LiveSnapshot } from './live.ts';

	let { first }: { first: ArtifactrPage } = $props();

	let snap = $state<LiveSnapshot>(untrack(() => ({ ...first, error: null })));
	let page = untrack(() => first.page);
	const query = () => page === 1 ? '' : 'page=' + page;
	const live = createLiveList(
		'archived', untrack(() => first), (next) => {
			snap = next;
			if (!next.error) {
				page = next.page;
				replaceState(location.pathname + (query() ? '?' + query() : ''), {});
			}
		}, getContext<BandContext | undefined>(BAND_COUNTS_CONTEXT), query
	);
	function select(value: number) {
		page = value;
		void live.reload();
	}
	let note = $state<string | null>(null);
	let armed = $state<string | null>(null);
	// The item of the last Delete click: the confirm dialog names it, also when the live refresh drops its row.
	let target = $state<ArtifactrItem | null>(null);
	let dialog: HTMLDialogElement | undefined = $state();

	const actions = createRowActions({
		write: (action, slug) => writeArtifact(action, slug),
		onArmed: (slug) => (armed = slug)
	});

	async function press(item: ArtifactrItem, action: ArtifactrAction) {
		note = null;
		note = (await pressRow(actions, live, item, action))?.message ?? null;
	}

	// The half of the screen for the confirm dialog: the half away from the Delete click of the row.
	let half = $state<'top' | 'bottom'>('bottom');

	function askDelete(item: ArtifactrItem, event: MouseEvent) {
		target = item;
		half = event.clientY > window.innerHeight / 2 ? 'top' : 'bottom';
		void press(item, 'delete');
	}

	// The Delete click of a row arms the item and opens the confirm dialog in the other half of the screen, so no
	// button of the dialog is under that click. The open dialog holds the arm: the time limit does not close it. Cancel,
	// Escape, a click outside the box and the confirm close it; the close disarms. A confirm sooner than CONFIRM_MIN_MS
	// writes nothing.
	$effect(() => {
		if (!dialog) return;
		if (armed !== null && !dialog.open) {
			dialog.showModal();
			actions.hold();
		} else if (armed === null && dialog.open) {
			dialog.close();
		}
	});

	onMount(() => {
		const stop = live.start();
		// A click outside the box of the confirm dialog disarms: a click on its backdrop, or on the page.
		const onClick = (event: MouseEvent) => {
			if (!(event.target instanceof Element) || !event.target.closest('.confirm-box')) actions.disarm();
		};
		document.addEventListener('click', onClick, true);
		return () => {
			stop();
			document.removeEventListener('click', onClick, true);
		};
	});
</script>

<svelte:head>
	<title>Archive - Artifactr - servr</title>
</svelte:head>

<section class="artifactr">
	<p class="facts"><span>{snap.total} archived</span></p>
	<p class="back"><a href="/artifactr">Back to artifactr</a></p>
	{#if note}
		<p class="note" role="status">{note}</p>
	{/if}
	{#if snap.error}
		<p class="note" role="status">The list did not load in full: {snap.error.message}</p>
	{/if}
	{#if !snap.items.length}
		<p class="empty">No artifact is archived.</p>
	{/if}

	<Pager page={snap.page} pages={snap.pages} {select} />
	<div class="list" hidden={!snap.items.length}>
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
				<!-- The data-label of a cell is its label in the narrow table, where the header row is hidden (artifactr.css). -->
				{#each snap.items as item (item.slug)}
					<tr data-slug={item.slug}>
						<td class="title"><a href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload>{item.title}</a></td>
						<td data-label="File">{item.file}</td>
						<td data-label="Repo">{item.repo || 'none'}</td>
						<td data-label="Created"><time datetime={item.created} title="{item.created} (UTC)">{localTime(item.created)}</time></td>
						<td data-label="Size">{humanSize(item.size)}</td>
						<td class="actions">
							<span class="row-actions">
								<button type="button" class="row-action" onclick={() => press(item, 'restore')}>Restore</button>
								<button
									type="button"
									class="row-action danger"
									class:armed={armed === item.slug}
									onclick={(event) => askDelete(item, event)}>Delete</button
								>
							</span>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>

	<dialog class="confirm {half}" aria-labelledby="confirm-title" bind:this={dialog} onclose={() => actions.disarm()}>
		<div class="confirm-box">
			<h2 id="confirm-title" title={target?.title}>Delete {target?.title ?? ''}?</h2>
			<p>The file is deleted for good.</p>
			<div class="confirm-actions">
				<button type="button" class="row-action" onclick={() => dialog?.close()}>Cancel</button>
				<button type="button" class="row-action danger" onclick={() => target && press(target, 'delete')}>Delete</button>
			</div>
		</div>
	</dialog>
</section>
