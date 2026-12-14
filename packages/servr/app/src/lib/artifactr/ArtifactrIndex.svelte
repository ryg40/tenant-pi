<script lang="ts">
	import { getContext, onMount, untrack } from 'svelte';
	import { replaceState } from '$app/navigation';
	import { writeArtifact, type ArtifactrItem, type ArtifactrPage } from '../client/artifactr.ts';
	import { BAND_COUNTS_CONTEXT, newSlugs, type BandContext } from '../client/shell.ts';
	import {
		COLUMNS, COLUMN_LABELS, TILES, createRowActions, fromFragment, humanSize, localTime,
		plural, toFragment, type Column, type View
	} from './list.ts';
	import { createLiveList, pressRow, type LiveSnapshot } from './live.ts';
	import Pager from './Pager.svelte';

	let { first }: { first: ArtifactrPage } = $props();
	let snap = $state<LiveSnapshot>(untrack(() => ({ ...first, error: null })));
	let view = $state<View>(fromFragment(location.hash || location.search));
	let note = $state<string | null>(null);
	let debounce: ReturnType<typeof setTimeout> | undefined;
	const band = getContext<BandContext | undefined>(BAND_COUNTS_CONTEXT);
	const actions = createRowActions({ write: (action, slug) => writeArtifact(action, slug) });
	const repos = $derived([...snap.repos].sort((a, b) => {
		if (!a.name || !b.name) return Number(!a.name) - Number(!b.name);
		return a.name.localeCompare(b.name);
	}));
	const live = createLiveList('live', untrack(() => first), (next) => {
		snap = next;
		if (!next.error) syncView();
	}, band, () => toFragment(view));

	// Keep old fragment links readable. Save a query so the same link also opens on the classic page.
	function save() {
		const query = toFragment(view);
		replaceState(location.pathname + (query ? '?' + query : ''), {});
	}

	function syncView() {
		if (view.repo !== null && !repos.some((option) => option.name === view.repo)) {
			view.repo = null;
			change();
		} else {
			view.page = snap.page;
			save();
		}
	}

	function change(page = 1, delay = 0) {
		clearTimeout(debounce);
		view.page = page;
		save();
		if (delay) debounce = setTimeout(() => void live.reload(), delay);
		else void live.reload();
	}

	// The badge and the marks use the same read. An opened viewer changes seen marks, not the store state.
	let lastFresh: ReadonlySet<string> | null = null;
	const fresh = $derived.by(() => (lastFresh = newSlugs(band?.counts() ?? null, lastFresh)));
	const freshCount = $derived(fresh?.size ?? 0);
	$effect(() => {
		const current = fresh;
		untrack(() => {
			if (!view.newOnly || !current) return;
			if (!current.size) view.newOnly = false;
			change(view.page);
		});
	});

	async function archiveRow(item: ArtifactrItem) {
		note = null;
		note = (await pressRow(actions, live, item, 'archive'))?.message ?? null;
	}

	function sortBy(column: Column) {
		const again = column === view.column && view.direction === 'ascending';
		view.column = column;
		view.direction = again ? 'descending' : 'ascending';
		change();
	}

	function setSort(value: string) {
		const [name, dir] = value.split(':');
		if (!(COLUMNS as readonly string[]).includes(name)) return;
		view.column = name as Column;
		view.direction = dir === 'asc' ? 'ascending' : 'descending';
		change();
	}

	function setGallery(gallery: boolean) {
		view.gallery = gallery;
		change();
	}

	function setWords(text: string) {
		view.words = text;
		change(1, 150);
	}

	function toggleNewOnly() {
		view.newOnly = !view.newOnly;
		change();
	}

	// The repo list: '*' is all repos; '=<name>' one repo ('=' alone: no repo).
	function setRepo(value: string) {
		view.repo = value.startsWith('=') ? value.slice(1) : null;
		change();
	}

	onMount(() => {
		const stop = live.start();
		syncView();
		const onHash = () => {
			view = fromFragment(location.hash || location.search);
			change(view.page);
		};
		window.addEventListener('hashchange', onHash);
		return () => {
			clearTimeout(debounce);
			window.removeEventListener('hashchange', onHash);
			stop();
		};
	});
</script>

{#snippet thumb(item: ArtifactrItem)}
	<a href="/v/{encodeURIComponent(item.slug)}" tabindex="-1" aria-hidden="true" data-sveltekit-reload>
		<span class="tile">{TILES[item.type]}</span>
		{#if item.thumbnail}
			{#key item.thumbnail}
				<img loading="lazy" width="256" height="160" alt=""
					src="/a/{encodeURIComponent(item.slug)}?thumb={encodeURIComponent(item.thumbnail)}"
					onerror={(event) => (event.currentTarget.hidden = true)} />
			{/key}
		{/if}
	</a>
{/snippet}

{#snippet repoCell(item: ArtifactrItem)}
	{#if item.repo}
		<button type="button" class="repo" title="Filter by this repo" onclick={() => setRepo('=' + item.repo)}>{item.repo}</button>
	{:else}
		<span class="none">none</span>
	{/if}
{/snippet}

{#snippet updatedCell(item: ArtifactrItem)}
	<time datetime={item.updated ?? item.created} title="{item.updated ?? item.created} (UTC)">{localTime(item.updated ?? item.created)}</time>
	{#if item.updated}
		<span class="created">created <time datetime={item.created} title="{item.created} (UTC)">{localTime(item.created)}</time></span>
	{/if}
{/snippet}

{#snippet nameCell(item: ArtifactrItem)}
	<!-- The mark "New": a word in the title link; the hidden comma keeps it apart from the title for a screen reader. -->
	<a class="title" href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload
		>{item.title}{#if fresh?.has(item.slug)}<span class="new-mark"><span class="hidden-label">{', '}</span>New</span>{/if}</a
	>
	<span class="file">{item.file}</span>
	<span class="row-actions">
		<a class="download" href="/d/{encodeURIComponent(item.slug)}" download data-sveltekit-reload>Download</a>
		<button type="button" class="row-action" onclick={() => archiveRow(item)}>Archive</button>
	</span>
{/snippet}

{#snippet card(item: ArtifactrItem)}
	<article class="card" data-slug={item.slug}>
		<div class="thumb">{@render thumb(item)}</div>
		<div class="name">{@render nameCell(item)}</div>
		<span class="meta"><span class="type">{item.type}</span></span>
		<span class="meta">{@render repoCell(item)}</span>
		<span class="meta">{@render updatedCell(item)}</span>
	</article>
{/snippet}

{#snippet row(item: ArtifactrItem)}
	<tr data-slug={item.slug}>
		<td class="thumb">{@render thumb(item)}</td>
		<td class="name">{@render nameCell(item)}</td>
		<td data-label={COLUMN_LABELS.type}><span class="type">{item.type}</span></td>
		<td data-label={COLUMN_LABELS.repo}>{@render repoCell(item)}</td>
		<td data-label={COLUMN_LABELS.updated}>{@render updatedCell(item)}</td>
		<td class="size" data-label={COLUMN_LABELS.size}>{humanSize(item.size)}</td>
	</tr>
{/snippet}

<svelte:head>
	<title>Artifactr - servr</title>
</svelte:head>

<section class="artifactr" data-view={view.gallery ? 'gallery' : 'table'}>
	<p class="facts">
		<span>{plural(snap.total, 'artifact')}</span>
		{#if snap.counts.archived}
			<a href="/artifactr/archive">{snap.counts.archived} archived</a>
		{/if}
		<span>{snap.retention}</span>
	</p>
	{#if note}
		<p class="note" role="status">{note}</p>
	{/if}
	{#if snap.error}
		<p class="note" role="status">
			The page did not load: {snap.error.message}
			<button type="button" class="row-action" onclick={() => void live.reload()}>Load again</button>
		</p>
	{/if}

	{#if snap.counts.live}
		<div class="tools">
			<input
				class="filter"
				type="search"
				placeholder="Filter by title, file, repo or type"
				aria-label="Filter the artifacts"
				autocomplete="off"
				value={view.words}
				oninput={(event) => setWords(event.currentTarget.value)}
			/>
			{#if fresh}
				<button
					type="button"
					class="new-only"
					aria-pressed={view.newOnly && freshCount > 0}
					disabled={freshCount === 0}
					onclick={toggleNewOnly}>New only ({freshCount})</button
				>
			{/if}
			<label
				>Repo
				<select value={view.repo === null ? '*' : '=' + view.repo} onchange={(event) => setRepo(event.currentTarget.value)}>
					<option value="*">All repos</option>
					{#each repos as option (option.name)}
						<option value={'=' + option.name}>{option.name || 'No repo'} ({option.count})</option>
					{/each}
				</select>
			</label>
			<div class="views" role="group" aria-label="View">
				<button type="button" aria-pressed={!view.gallery} onclick={() => setGallery(false)}>Table</button>
				<button type="button" aria-pressed={view.gallery} onclick={() => setGallery(true)}>Gallery</button>
			</div>
			<!-- The gallery has no header row, so it shows the Sort select. The table sorts with its header row and hides the
			     select (artifactr.css), except below a content width of 600px, where the header row is hidden. -->
			<label class="sorter"
				>Sort
				<select
					value="{view.column}:{view.direction === 'ascending' ? 'asc' : 'desc'}"
					onchange={(event) => setSort(event.currentTarget.value)}
				>
					{#each COLUMNS as column (column)}
						<option value="{column}:asc">{COLUMN_LABELS[column]} ascending</option>
						<option value="{column}:desc">{COLUMN_LABELS[column]} descending</option>
					{/each}
				</select>
			</label>
		</div>
	{:else}
		<p class="empty">No artifact is on the main list.</p>
	{/if}
	<Pager page={snap.page} pages={snap.pages} select={change} />
	{#if snap.counts.live && !snap.items.length}
		<p class="empty">No artifact matches the filter.</p>
	{/if}

	<div class="list" hidden={!snap.items.length}>
		{#if view.gallery}
			<div class="gallery">
				{#each snap.items as item (item.slug)}
					{@render card(item)}
				{/each}
			</div>
		{:else}
			<table>
				<thead>
					<tr>
						<th scope="col" class="thumb"><span class="hidden-label">Preview</span></th>
						{#each COLUMNS as column (column)}
							<th scope="col" aria-sort={view.column === column ? view.direction : 'none'}>
								<button type="button" onclick={() => sortBy(column)}
									>{COLUMN_LABELS[column]}<span class="dir" aria-hidden="true"></span></button
								>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each snap.items as item (item.slug)}
						{@render row(item)}
					{/each}
				</tbody>
			</table>
		{/if}
	</div>
</section>
