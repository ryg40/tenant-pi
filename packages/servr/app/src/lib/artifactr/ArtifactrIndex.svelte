<script lang="ts">
	// The main list of Artifactr: the table or the gallery, the sort, the filter, the repo filter, the view state in
	// the URL fragment, the live previews on demand and the live refresh. The rules are those of the classic page
	// (packages/servr/server/web/index.js). Up to LONG_LIST rows each row is in the page, so the find of the browser
	// reaches each title; the gallery skips the paint of the cards away from the window with content-visibility
	// (artifactr.css). A longer list draws only the rows near the window (LongList.svelte).
	import { onMount, untrack } from 'svelte';
	import { replaceState } from '$app/navigation';
	import { writeArtifact, type ArtifactrItem, type ArtifactrPage } from '../client/artifactr.ts';
	import {
		COLUMNS,
		COLUMN_LABELS,
		TILES,
		createRowActions,
		filterItems,
		fromFragment,
		humanSize,
		localTime,
		plural,
		repoOptions,
		sortItems,
		toFragment,
		type Column,
		type View
	} from './list.ts';
	import { createLiveList, pressRow, type LiveSnapshot } from './live.ts';

	let { first }: { first: ArtifactrPage } = $props();

	// ---------------------------------------------------------------------------
	// The list and the live refresh
	// ---------------------------------------------------------------------------
	let snap = $state<LiveSnapshot>(untrack(() => ({ items: [...first.items], counts: first.counts, retention: first.retention, error: null })));
	let complete = $state(untrack(() => first.next === null));
	const live = createLiveList('live', untrack(() => first), (next) => (snap = next));

	let view = $state<View>(fromFragment(typeof location === 'undefined' ? '' : location.hash));
	// The sort works on the current order, as the classic page does: equal keys keep the order of the last sort. A
	// list that only lost rows keeps its order; a new list from the server is sorted from the server order.
	let ordered = $state<ArtifactrItem[]>(untrack(() => sortItems(snap.items, view)));
	let orderedFrom = untrack(() => snap.items);
	let orderedBy = untrack(() => `${view.column}:${view.direction}`);
	$effect(() => {
		const items = snap.items;
		const key = `${view.column}:${view.direction}`;
		untrack(() => {
			if (items === orderedFrom && key === orderedBy) return;
			let base = ordered;
			if (items !== orderedFrom) {
				const old = new Set(ordered);
				const present = new Set(items.map((item) => item.slug));
				base = items.every((item) => old.has(item)) ? ordered.filter((item) => present.has(item.slug)) : items;
			}
			ordered = base === ordered && key === orderedBy ? base : sortItems(base, view);
			orderedFrom = items;
			orderedBy = key;
		});
	});
	const shown = $derived(filterItems(ordered, view));
	const repos = $derived(repoOptions(snap.items));
	let note = $state<string | null>(null);

	const save = () => {
		const hash = toFragment(view);
		replaceState(hash ? `#${hash}` : location.pathname + location.search, {});
	};

	// A repo pick that the full list no longer holds goes back to all repos.
	$effect(() => {
		if (complete && view.repo !== null && !repos.some((option) => option.name === view.repo)) {
			untrack(() => {
				view.repo = null;
				save();
			});
		}
	});

	const actions = createRowActions({ write: (action, slug) => writeArtifact(action, slug) });

	async function archiveRow(item: ArtifactrItem) {
		note = null;
		release(item.slug);
		note = (await pressRow(actions, live, item, 'archive'))?.message ?? null;
	}

	let listEl: HTMLElement | undefined = $state();

	// ---------------------------------------------------------------------------
	// A long list. With all rows in the page, the switch to the gallery took 80 ms at 300 rows, 124 ms at 500 and
	// 232 ms at 1,000 on the phone profile. Above LONG_LIST rows the page draws only the rows near the
	// window. It loads LongList.svelte, and @tanstack/svelte-virtual with it, only when the list is that long; a failed
	// load keeps all rows in the page.
	// ---------------------------------------------------------------------------
	const LONG_LIST = 400;
	let LongList = $state<typeof import('./LongList.svelte').default | null>(null);
	const long = $derived(LongList !== null && shown.length > LONG_LIST);
	$effect(() => {
		if (LongList || Math.max(snap.items.length, snap.counts.live) <= LONG_LIST) return;
		import('./LongList.svelte').then(
			(module) => (LongList = module.default),
			() => {}
		);
	});
	const measured = (node: HTMLElement, measure?: (node: HTMLElement) => void) => measure?.(node);

	// ---------------------------------------------------------------------------
	// The live previews: a frame of /a/<slug>?thumb only on demand, never more than LIVE_FRAMES at one time.
	// - Gallery: the cards in view, from the top; the card under the pointer or with the focus first. A large page
	//   (above LARGE_BYTES) gets a frame only when the pointer or the focus rests on its card, or after a tap on its
	//   Load preview button (on a screen with no hover).
	// - Table: no frame at load. On a screen with hover, the row under the pointer or with the focus shows one frame in
	//   a card (the peek).
	// The page looks at the view only after the scroll, the window size and the rows are quiet for SETTLE_MS, and
	// at most LOADS previews start at one time. A preview that needs more than LOAD_MS frees its place.
	// An artifact is untrusted HTML: the frame has the sandbox attribute with no allow-same-origin.
	// ---------------------------------------------------------------------------
	const LIVE_FRAMES = 12;
	const LARGE_BYTES = 1024 * 1024;
	const LOADS = 2;
	const LOAD_MS = 4000;
	const SETTLE_MS = 150;
	const PEEK_MS = 300;

	let theme = $state('');
	let frames = $state<string[]>([]); // the slugs with a live frame in the gallery
	let ready = $state<Record<string, true>>({});
	let wanted: string[] = [];
	let loading = 0;
	const pending = new Map<string, ReturnType<typeof setTimeout>>();
	const asked = new Set<string>(); // the large cards in view that the reader asked a frame for
	let pointed: string | null = null;

	const frameSrc = (slug: string) =>
		`/a/${encodeURIComponent(slug)}?thumb${theme ? `&theme=${encodeURIComponent(theme)}` : ''}`;

	function frameDone(slug: string) {
		const timer = pending.get(slug);
		if (timer === undefined) return;
		clearTimeout(timer);
		pending.delete(slug);
		loading -= 1;
		ready = { ...ready, [slug]: true };
		pump();
	}

	function release(slug: string) {
		if (!frames.includes(slug)) return;
		frames = frames.filter((name) => name !== slug);
		if (pending.has(slug)) {
			clearTimeout(pending.get(slug));
			pending.delete(slug);
			loading -= 1;
		}
		const { [slug]: _, ...rest } = ready;
		ready = rest;
	}

	function pump() {
		for (const slug of wanted) {
			if (loading >= LOADS) return;
			if (frames.includes(slug)) continue;
			loading += 1;
			pending.set(slug, setTimeout(() => frameDone(slug), LOAD_MS));
			frames = [...frames, slug];
		}
	}

	const cardOf = (slug: string) => listEl?.querySelector<HTMLElement>(`[data-slug="${CSS.escape(slug)}"]`) ?? null;
	const inView = (node: HTMLElement | null) => {
		if (!node) return false;
		const box = node.getBoundingClientRect();
		return box.height > 0 && box.bottom > 0 && box.top < innerHeight;
	};

	function lookAtView() {
		// A hidden page starts no frame. It keeps its frames, so the page is complete when it shows again.
		if (document.hidden) return;
		wanted = [];
		if (view.gallery && listEl) {
			if (pointed && !inView(cardOf(pointed))) pointed = null;
			if (pointed) {
				wanted.push(pointed);
				if (cardOf(pointed)?.classList.contains('large')) asked.add(pointed);
			}
			for (const slug of Array.from(asked)) {
				if (!inView(cardOf(slug))) asked.delete(slug);
			}
			for (const card of listEl.querySelectorAll<HTMLElement>('.card[data-slug]')) {
				if (wanted.length >= LIVE_FRAMES) break;
				const slug = card.dataset.slug ?? '';
				if (slug === pointed) continue;
				const box = card.getBoundingClientRect();
				// The cards follow the order of the grid: no card after the first card below the window is in view.
				if (box.top >= innerHeight) break;
				if (box.bottom <= 0) continue;
				if (!card.classList.contains('large') || asked.has(slug)) wanted.push(slug);
			}
		} else {
			asked.clear();
		}
		for (const slug of frames) {
			if (!wanted.includes(slug)) release(slug);
		}
		pump();
	}

	let settle: ReturnType<typeof setTimeout> | undefined;
	function lookSoon() {
		wanted = []; // A frame that finishes before the check must not start a row from the old view.
		clearTimeout(settle);
		settle = setTimeout(lookAtView, SETTLE_MS);
	}

	// The peek of the table view: one frame in a card below (or above) the row.
	let peekSlug = $state<string | null>(null);
	let peekReady = $state(false);
	let peekTop = $state(0);
	let peekLeft = $state(0);
	let peekShown = $state(false);
	let peekTimer: ReturnType<typeof setTimeout> | undefined;
	let peekWant: string | null = null;

	function hidePeek() {
		clearTimeout(peekTimer);
		peekWant = null;
		peekSlug = null;
		peekShown = false;
		peekReady = false;
	}

	function showPeek(slug: string | null, anchor: HTMLElement | null) {
		if (slug === peekWant) return;
		hidePeek();
		// A screen with no hover gets no peek: a tap on a row opens the viewer.
		if (!slug || !anchor || view.gallery || !matchMedia('(hover: hover)').matches) return;
		peekWant = slug;
		peekTimer = setTimeout(() => {
			if (peekWant !== slug || !anchor.isConnected) return;
			peekSlug = slug;
			peekReady = false;
			peekShown = true;
			const box = anchor.getBoundingClientRect();
			// The size of the peek card: --peek-w and --peek-h of artifactr.css with the border.
			const size = { width: 386, height: 242 };
			const below = box.bottom + 6;
			peekTop = Math.round(below + size.height <= innerHeight ? below : Math.max(6, box.top - size.height - 6));
			peekLeft = Math.round(Math.max(6, Math.min(box.left, innerWidth - size.width - 6)));
		}, PEEK_MS);
	}

	// The card that the pointer, the focus or the Load preview button of a large card asks a frame for.
	function pointCard(slug: string) {
		pointed = slug;
		lookSoon();
	}

	// The row that the pointer or the focus asks a preview for: its tile or its title, and no other part of the row.
	function point(target: EventTarget | null) {
		if (!(target instanceof Element)) return;
		if (view.gallery) {
			const slug = target.closest<HTMLElement>('.card[data-slug]')?.dataset.slug ?? null;
			if (slug && slug !== pointed) pointCard(slug);
		} else {
			const part = target.closest('.thumb a, a.title');
			const row = part?.closest<HTMLElement>('tr[data-slug]') ?? null;
			showPeek(row?.dataset.slug ?? null, row?.querySelector<HTMLElement>('td.name') ?? null);
		}
	}

	// ---------------------------------------------------------------------------
	// The view controls
	// ---------------------------------------------------------------------------
	function sortBy(column: Column) {
		const again = column === view.column && view.direction === 'ascending';
		view.column = column;
		view.direction = again ? 'descending' : 'ascending';
		save();
	}

	function setSort(value: string) {
		const [name, dir] = value.split(':');
		if (!(COLUMNS as readonly string[]).includes(name)) return;
		view.column = name as Column;
		view.direction = dir === 'asc' ? 'ascending' : 'descending';
		save();
	}

	function setGallery(gallery: boolean) {
		view.gallery = gallery;
		save();
	}

	function setWords(text: string) {
		view.words = text;
		save();
	}

	// The repo list: '*' is all repos; '=<name>' one repo ('=' alone: no repo).
	function setRepo(value: string) {
		view.repo = value.startsWith('=') ? value.slice(1) : null;
		save();
	}

	// The view changes the rows: hide the peek and look at the view again.
	$effect(() => {
		void shown;
		void view.gallery;
		untrack(() => {
			hidePeek();
			lookSoon();
		});
	});

	onMount(() => {
		theme = document.documentElement.dataset.theme ?? '';
		const stop = live.start();
		if (!complete) void live.loadRest().then(() => (complete = true));
		const onScroll = () => {
			hidePeek();
			lookSoon();
		};
		const onResize = () => {
			hidePeek();
			lookSoon();
		};
		const onHash = () => {
			view = fromFragment(location.hash);
		};
		const onTheme = () => {
			theme = document.documentElement.dataset.theme ?? '';
			for (const slug of frames) release(slug);
			hidePeek();
			lookSoon();
		};
		const onKey = (event: KeyboardEvent) => {
			if (event.key === 'Escape') hidePeek();
		};
		window.addEventListener('scroll', onScroll, { passive: true });
		window.addEventListener('resize', onResize);
		window.addEventListener('hashchange', onHash);
		document.addEventListener('visibilitychange', lookSoon);
		document.addEventListener('servr-theme', onTheme);
		document.addEventListener('keydown', onKey);
		return () => {
			stop();
			clearTimeout(settle);
			clearTimeout(peekTimer);
			for (const timer of pending.values()) clearTimeout(timer);
			window.removeEventListener('scroll', onScroll);
			window.removeEventListener('resize', onResize);
			window.removeEventListener('hashchange', onHash);
			document.removeEventListener('visibilitychange', lookSoon);
			document.removeEventListener('servr-theme', onTheme);
			document.removeEventListener('keydown', onKey);
		};
	});
</script>

{#snippet thumb(item: ArtifactrItem)}
	<a href="/v/{encodeURIComponent(item.slug)}" tabindex="-1" aria-hidden="true" data-sveltekit-reload>
		<span class="tile" data-size={humanSize(item.size)}>{TILES[item.type]}</span>
		{#if view.gallery && frames.includes(item.slug)}
			<iframe
				src={frameSrc(item.slug)}
				sandbox="allow-scripts"
				scrolling="no"
				tabindex="-1"
				title=""
				class:ready={ready[item.slug]}
				onload={() => frameDone(item.slug)}
			></iframe>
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
	<a class="title" href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload>{item.title}</a>
	<span class="file">{item.file}</span>
	<span class="row-actions">
		<a class="download" href="/d/{encodeURIComponent(item.slug)}" download data-sveltekit-reload>Download</a>
		<button type="button" class="row-action" onclick={() => archiveRow(item)}>Archive</button>
	</span>
{/snippet}

{#snippet card(item: ArtifactrItem)}
	<article class="card" class:large={item.size > LARGE_BYTES} data-slug={item.slug}>
		<div class="thumb">
			{@render thumb(item)}
			{#if item.size > LARGE_BYTES && !frames.includes(item.slug)}
				<button
					type="button"
					class="row-action load"
					aria-label="Load preview of {item.title}"
					onclick={() => pointCard(item.slug)}>Load preview</button
				>
			{/if}
		</div>
		<div class="name">{@render nameCell(item)}</div>
		<span class="meta"><span class="type">{item.type}</span></span>
		<span class="meta">{@render repoCell(item)}</span>
		<span class="meta">{@render updatedCell(item)}</span>
	</article>
{/snippet}

<!-- The index and the measure come from LongList.svelte: a row of a long list. The data-label of a cell is its label
     in the narrow table, where the header row is hidden (artifactr.css). -->
{#snippet row(item: ArtifactrItem, index?: number, measure?: (node: HTMLElement) => void)}
	<tr data-slug={item.slug} data-index={index} use:measured={measure}>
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
		<span>{plural(shown.length, 'artifact')}</span>
		{#if snap.counts.archived}
			<a href="/artifactr/archive">{snap.counts.archived} archived</a>
		{/if}
		<span>{snap.retention}</span>
	</p>
	{#if note}
		<p class="note" role="status">{note}</p>
	{/if}
	{#if snap.error}
		<p class="note" role="status">The list did not load in full: {snap.error.message}</p>
	{/if}

	{#if snap.items.length}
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
			<label
				>Repo
				<select value={view.repo === null ? '*' : '=' + view.repo} onchange={(event) => setRepo(event.currentTarget.value)}>
					<option value="*">All repos</option>
					{#each repos as option (option.name)}
						<option value={'=' + option.name}>{option.label}</option>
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
	{#if snap.items.length && !shown.length}
		<p class="empty">No artifact matches the filter.</p>
	{/if}

	<div
		class="list"
		bind:this={listEl}
		hidden={!shown.length}
		onmouseover={(event) => point(event.target)}
		onfocusin={(event) => point(event.target)}
		onfocusout={() => hidePeek()}
		onmouseleave={() => {
			pointed = null;
			hidePeek();
		}}
		role="presentation"
	>
		{#if view.gallery}
			{#if long && LongList}
				<LongList items={shown} gallery list={listEl} {card} {row} />
			{:else}
				<div class="gallery">
					{#each shown as item (item.slug)}
						{@render card(item)}
					{/each}
				</div>
			{/if}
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
					{#if long && LongList}
						<LongList items={shown} gallery={false} list={listEl} {card} {row} />
					{:else}
						{#each shown as item (item.slug)}
							{@render row(item)}
						{/each}
					{/if}
				</tbody>
			</table>
		{/if}
	</div>

	<div class="peek" hidden={!peekShown} style:top="{peekTop}px" style:left="{peekLeft}px">
		{#if peekSlug}
			<iframe
				src={frameSrc(peekSlug)}
				sandbox="allow-scripts"
				scrolling="no"
				tabindex="-1"
				title=""
				class:ready={peekReady}
				onload={() => (peekReady = true)}
			></iframe>
		{/if}
	</div>
</section>
