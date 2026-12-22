<script lang="ts">
	import { getContext, onMount, untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { replaceState } from '$app/navigation';
	import { writeArtifact, type ArtifactrAction, type ArtifactrItem, type ArtifactrPage } from '../client/artifactr.ts';
	import { BAND_COUNTS_CONTEXT, getBandCounts, newSlugs, type BandContext } from '../client/shell.ts';
	import {
		COLUMNS, COLUMN_LABELS, REPAIR_CODE, TILES, createActions, fromFragment, humanSize, localTime,
		kept, range, retryable, sameTarget, toFragment, type ActionState, type Column, type Failure, type Outcome
	} from './list.ts';
	import { createLiveList, readTargets, type LiveSnapshot } from './live.ts';
	import Pager from './Pager.svelte';

	let { first, archived = false }: { first: ArtifactrPage; archived?: boolean } = $props();
	const list = untrack(() => archived ? 'archived' : 'live');
	const readView = () => fromFragment(location.hash || location.search, archived);
	let snap = $state.raw<LiveSnapshot>(untrack(() => ({ ...first, error: null })));
	let view = $state(untrack(readView));
	let debounce: ReturnType<typeof setTimeout> | undefined;
	let switching = $state(false);
	let filters = $state(false);
	let selecting = $state(false);
	// The same breakpoint as in artifactr.css.
	const narrow = new MediaQuery('max-width: 860px', false);
	// `selecting` can stay on when the screen gets wider, where the page has no `Done` button.
	const titleOpens = $derived(!(selecting && narrow.current));
	let focused = $state('');
	let details: HTMLDialogElement;
	let showDetails = $state(false);
	let now = $state(Date.now());
	const current = $derived(snap.items.find((item) => item.slug === focused) ?? snap.items[0]);
	const repos = $derived([...snap.repos].sort((a, b) => {
		if (!a.name || !b.name) return Number(!a.name) - Number(!b.name);
		return a.name.localeCompare(b.name);
	}));
	const groups = $derived.by(() => {
		// While a new order loads, the old page may still have non-adjacent rows for the same repo.
		const groups = new Map<string, ArtifactrItem[]>();
		for (const item of snap.items) {
			const name = view.grouped ? item.repo : '';
			const rows = groups.get(name);
			if (rows) rows.push(item);
			else groups.set(name, [item]);
		}
		return [...groups];
	});

	const band = getContext<BandContext | undefined>(BAND_COUNTS_CONTEXT);
	let lastFresh: ReadonlySet<string> | null = null;
	const fresh = $derived.by(() => (lastFresh = newSlugs(band?.counts() ?? null, lastFresh)));
	const filtered = $derived(Boolean(view.words) || view.repo !== null);
	const actionState = $state<ActionState>({ checked: new Map() });
	const actions = createActions(writeArtifact, actionState);
	const checked = $derived(actionState.checked);
	const result = $derived(actionState.result);
	let anchor: string | null = null;
	let epoch = 0;
	let busy = $state(false);
	let note = $state('');
	let pending = $state.raw<readonly ArtifactrItem[]>([]);
	let top = $state(false);
	let dialog = $state<HTMLDialogElement>();
	const locked = $derived(busy || switching || !!snap.error);
	const targets = $derived([...checked.values()]);
	const unseen = $derived(targets.filter((item) => fresh?.has(item.slug)));
	const offPage = $derived(checked.size - snap.items.filter((item) => checked.has(item.slug)).length);
	const past = { archive: 'archived', restore: 'restored', delete: 'deleted', seen: 'marked as seen' };
	const undo = $derived(result?.action === 'archive' ? 'restore' : result?.action === 'restore' ? 'archive' : null);

	const live = createLiveList(list, untrack(() => first), (next) => {
		switching = false;
		const update = next.error ? null : actions.refresh(next.items, next.archiveState !== snap.archiveState);
		if (pending.length && (!update || update.stale)) {
			cancel();
			note = 'The archive changed. Check the items and confirm again.';
		}
		if (update?.changed.length) {
			anchor = null;
			note = 'Some checked items changed. Check them again: ' + update.changed.map((row) => row.title).join(', ');
		}
		if (!next.items.some((item) => item.slug === focused)) details?.close();
		snap = next;
		if (next.error) return;
		view.page = snap.page;
		save();
	}, band, () => toFragment(view));

	function save() {
		replaceState(location.pathname + '?' + toFragment(view), {});
	}

	function clear() {
		epoch++;
		anchor = null;
		actions.clear();
		note = '';
	}

	function change(page = 1, delay = 0) {
		clearTimeout(debounce);
		anchor = null;
		view.page = page;
		switching = true;
		save();
		if (delay) debounce = setTimeout(() => void live.reload(), delay);
		else void live.reload();
	}

	function filter(options: Partial<typeof view>, delay = 0) {
		clear();
		Object.assign(view, options);
		change(1, delay);
	}

	function order(grouped: boolean, sort = 'created:desc') {
		const [column, dir] = sort.split(':');
		view.column = column as Column;
		view.direction = dir === 'asc' ? 'ascending' : 'descending';
		view.grouped = grouped;
		change();
	}

	// A viewer or a seen write changes the badge without changing the store hash.
	$effect(() => {
		const latest = fresh;
		untrack(() => {
			if (!view.newOnly || !latest) return;
			if (!latest.size) view.newOnly = false;
			change(view.page);
		});
	});

	function check(rows: readonly ArtifactrItem[], on: boolean) {
		anchor = null;
		actions.check(rows, on);
		note = '';
	}

	function checkRow(item: ArtifactrItem, event: MouseEvent & { currentTarget: HTMLInputElement }) {
		check(event.shiftKey ? range(snap.items, anchor, item) : [item], event.currentTarget.checked);
		anchor = item.slug;
	}

	async function allNew() {
		if (locked || !fresh || filtered) return;
		const mine = epoch;
		const slugs = new Set(fresh);
		const known = [...checked.values(), ...snap.items].filter((item) => slugs.has(item.slug));
		busy = true;
		const read = await readTargets('live', slugs, true);
		busy = false;
		if (mine !== epoch) return;
		if (!read.ok || read.value.size !== slugs.size ||
			known.some((item) => !sameTarget(item, read.value.get(item.slug)))) {
			note = 'The new list could not be verified. Refresh and select again.';
			band?.refresh();
			return;
		}
		clear();
		actions.check([...read.value.values()], true);
	}

	function cancel() {
		actions.cancel();
		pending = [];
	}

	$effect(() => {
		if (dialog && !dialog.open) dialog.showModal();
	});

	async function finish(task: Promise<Outcome>) {
		busy = true;
		await task;
		await live.written();
		busy = false;
	}

	function start(action: ArtifactrAction, items?: ArtifactrItem | readonly ArtifactrItem[], event?: MouseEvent, keep?: Failure[]) {
		if (locked || pending.length) return;
		details.close();
		note = '';
		const task = items && 'slug' in items ? actions.single(action, items) : actions.start(action, items, keep);
		if (task) void finish(task);
		else if (actions.pending.length) {
			top = (event?.clientY ?? 0) > window.innerHeight / 2;
			pending = actions.pending;
		}
	}

	function confirm() {
		const task = actions.confirm();
		if (task) {
			pending = [];
			void finish(task);
		}
	}

	async function retry(outcome: Outcome, event: MouseEvent) {
		if (locked || actionState.guarded) return;
		const mine = epoch;
		const rows = retryable(outcome).map(({ item }) => item);
		if (!rows.length) return;
		// A lost reply might mean the server already applied the action. Check membership before any retry.
		busy = true;
		const read = await readTargets(rows[0].archived ? 'archived' : 'live', new Set(rows.map((row) => row.slug)));
		// The background badge refresh can still be in flight after a lost reply.
		const counts = outcome.action === 'seen' ? await getBandCounts() : null;
		const stillNew = counts?.ok ? newSlugs(counts.value) : null;
		busy = false;
		if (mine !== epoch || outcome !== result) return;
		if (!read.ok || rows.some((item) => !sameTarget(item, read.value.get(item.slug)) ||
			(outcome.action === 'seen' && !stillNew?.has(item.slug)))) {
			note = 'Some items changed or could not be verified. Check the list before a new action.';
			void live.reload();
			return;
		}
		// The items that only a repair in a shell can change keep their line and repair text in the new outcome.
		start(outcome.action, rows, event, kept(outcome));
	}

	onMount(() => {
		const stop = live.start();
		if (view.page !== first.page) {
			view.page = first.page;
			save();
		}
		const clock = setInterval(() => (now = Date.now()), 60_000);
		const onHash = () => {
			cancel();
			clear();
			view = readView();
			change(view.page);
		};
		window.addEventListener('hashchange', onHash);
		return () => {
			epoch++;
			cancel();
			clearTimeout(debounce);
			clearInterval(clock);
			window.removeEventListener('hashchange', onHash);
			stop();
		};
	});
</script>

<svelte:window onkeydown={(event) => {
	if (event.key === 'Escape' && !pending.length && !details.open) clear();
}} />

<svelte:head>
	<title>{archived ? 'Archive - ' : ''}Artifactr - servr</title>
</svelte:head>

{#snippet preview(item: ArtifactrItem)}
	<span class="picture">
		{TILES[item.type]}
		{#if item.thumbnail}
			{#key item.thumbnail}
				<img loading="lazy" width="1280" height="800" alt=""
					src="/a/{encodeURIComponent(item.slug)}?thumb={encodeURIComponent(item.thumbnail)}"
					onerror={(event) => (event.currentTarget.hidden = true)} />
			{/key}
		{/if}
	</span>
{/snippet}

{#snippet badge(item: ArtifactrItem)}
	{#if item.archived}
		<span class="tag archived">Archived</span>
	{:else if fresh?.has(item.slug)}
		<span class="tag new">NEW</span>
	{:else if fresh}
		<span class="tag seen">Seen</span>
	{/if}
	{#if item.expires && item.expires !== 'never'}
		{@const left = Date.parse(item.expires) - now}
		{#if left <= 0}
			<span class="tag expired">Expired · pending removal</span>
		{:else if left <= 3 * 86400000}
			<span class="tag soon">Expires soon</span>
		{/if}
	{/if}
{/snippet}

{#snippet buttons(item: ArtifactrItem)}
	<div class="line actions">
		<a class="primary" href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload>Open viewer</a>
		{#if item.archived}
			<button disabled={locked} onclick={() => start('restore', item)}>Restore</button>
			<button class="danger" disabled={locked} onclick={(event) => start('delete', item, event)}>Delete…</button>
		{:else}
			{#if fresh?.has(item.slug)}
				<button class="mark" disabled={locked} onclick={() => start('seen', item)}>Mark as seen</button>
			{/if}
			<button disabled={locked} onclick={() => start('archive', item)}>Archive</button>
		{/if}
		<a href="/d/{encodeURIComponent(item.slug)}" download data-sveltekit-reload>Download</a>
	</div>
{/snippet}

{#snippet inspector(item: ArtifactrItem)}
	<div class="pane-head line">
		<strong>Preview &amp; details</strong>
		{@render badge(item)}
		<button class="phone push" onclick={() => details.close()}>Close</button>
	</div>
	<div class="inspector">
		<h2>{item.title}</h2>
		{@render preview(item)}
		<dl>
			<dt>Repository</dt><dd>{item.repo || 'No repo'}</dd>
			<dt>File</dt><dd>{item.file} · {item.type} · {humanSize(item.size)}</dd>
			<dt>Created</dt><dd>{localTime(item.created)}</dd>
			{#if item.updated}<dt>Updated</dt><dd>{localTime(item.updated)}</dd>{/if}
			{#if item.revision != null}<dt>Revision</dt><dd>{item.revision}</dd>{/if}
			{#if item.archivedAt}<dt>Archived</dt><dd>{localTime(item.archivedAt)}</dd>{/if}
			{#if item.titleFrom}<dt>Title source</dt><dd>{item.titleFrom}</dd>{/if}
			{#if item.expires}<dt>Expires</dt><dd>{item.expires === 'never' ? 'Never' : localTime(item.expires)}</dd>{/if}
		</dl>
		{@render buttons(item)}
	</div>
{/snippet}

{#snippet selectRows(rows: readonly ArtifactrItem[], label: string, group?: string)}
	{@const picked = rows.filter((item) => checked.has(item.slug)).length}
	<label class="line select-rows">
		<input type="checkbox" aria-label={group ? label + ': ' + group : undefined}
			disabled={locked || !rows.length} checked={!!picked && picked === rows.length}
			indeterminate={picked > 0 && picked < rows.length} onchange={(event) => check(rows, event.currentTarget.checked)} />
		{label}
	</label>
{/snippet}

{#snippet titleLine(item: ArtifactrItem)}
	<strong>{item.title}</strong>{@render badge(item)}
	<span class="tag">{item.type}</span>
	{#if item.revision}<span class="tag">rev {item.revision}</span>{/if}
{/snippet}

{#snippet row(item: ArtifactrItem)}
	<article data-slug={item.slug} class:chosen={checked.has(item.slug)} class:focused={current?.slug === item.slug}
		class:new={fresh?.has(item.slug)} class:archived={item.archived}>
		<label class="box">
			<input type="checkbox" checked={checked.has(item.slug)} disabled={locked}
				aria-label="Select {item.title}" onclick={(event) => checkRow(item, event)} />
		</label>
		<div class="entry">
			{@render preview(item)}
			<div class="copy">
				{#if titleOpens}
					<a class="line open" href="/v/{encodeURIComponent(item.slug)}" data-sveltekit-reload
						onfocus={() => (focused = item.slug)}>{@render titleLine(item)}</a>
				{:else}
					<!-- A link here would leave the page and lose the checks. The button below takes the tap. -->
					<div class="line">{@render titleLine(item)}</div>
				{/if}
				<div class="line meta">
					<span class="repo">{item.repo || 'No repo'}</span>
					<span>Created {localTime(item.created).slice(0, 16)}</span>
					{#if item.updated}<span>Updated {localTime(item.updated).slice(0, 16)}</span>{/if}
					<span>{item.file}</span><span>{humanSize(item.size)}</span>
				</div>
			</div>
			<!-- Covers the entry below the title link, because a button cannot hold a link. -->
			<button class="inspect" aria-label="Preview {item.title}" aria-pressed={current?.slug === item.slug}
				onfocus={() => (focused = item.slug)}
				onclick={() => {
					focused = item.slug;
					if (narrow.current) {
						showDetails = true;
						details.showModal();
					}
				}}></button>
		</div>
		{@render buttons(item)}
	</article>
{/snippet}

{#snippet pager()}
	{#if snap.pages > 1}
		<Pager page={snap.page} pages={snap.pages} select={(page) => {
			change(page);
			document.getElementById('artifact-list')?.scrollIntoView();
		}} />
	{/if}
{/snippet}

<section class="artifactr" class:selecting class:docked={checked.size || busy || note || result}>
	<div class="line header">
		<nav class="line" aria-label="Artifact lists">
			<a href={busy ? undefined : '/artifactr'} aria-disabled={busy} aria-current={!archived ? 'page' : undefined}>Live <span>{snap.counts.live}</span></a>
			<a href={busy ? undefined : '/artifactr/archive'} aria-disabled={busy} aria-current={archived ? 'page' : undefined}>Archived <span>{snap.counts.archived}</span></a>
		</nav>
		<span class="retention">{snap.retention}</span>
		<button class="phone push" onclick={() => {
			if (selecting) clear();
			selecting = !selecting;
		}}>{selecting ? 'Done' : 'Select'}</button>
	</div>

	<div class="line tools">
		<input type="search" aria-label="Filter the artifacts" autocomplete="off"
			placeholder="Search title, file, repo or type" value={view.words}
			oninput={(event) => filter({ words: event.currentTarget.value }, 150)} />
		<button class="phone" aria-expanded={filters} onclick={() => (filters = !filters)}>Filters{view.repo !== null || view.newOnly ? ' •' : ''}</button>
		<div class="line options" class:expanded={filters}>
			{#if !archived}
				<button aria-pressed={view.newOnly} disabled={!fresh?.size && !view.newOnly}
					onclick={() => filter({ newOnly: !view.newOnly })}>New only{fresh ? ' (' + fresh.size + ')' : ''}</button>
			{/if}
			<label>Repo
				<select value={view.repo === null ? '*' : '=' + view.repo} onchange={(event) => {
					const value = event.currentTarget.value;
					filter({ repo: value === '*' ? null : value.slice(1) });
				}}>
					<option value="*">All repos</option>
					{#if view.repo !== null && !repos.some((option) => option.name === view.repo)}
						<option value={'=' + view.repo}>{view.repo || 'No repo'} (0)</option>
					{/if}
					{#each repos as option (option.name)}
						<option value={'=' + option.name}>{option.name || 'No repo'} ({option.count})</option>
					{/each}
				</select>
			</label>
			<label>Sort
				<select value={view.grouped ? 'group' : view.column + (view.direction === 'ascending' ? ':asc' : ':desc')}
					onchange={(event) => order(false, event.currentTarget.value)}>
					{#if view.grouped}<option value="group" disabled>Grouped by repo</option>{/if}
					{#each COLUMNS as column (column)}
						<option value="{column}:desc">{COLUMN_LABELS[column]} descending</option>
						<option value="{column}:asc">{COLUMN_LABELS[column]} ascending</option>
					{/each}
				</select>
			</label>
			{#if !archived}
				<button aria-pressed={view.gallery} onclick={() => { view.gallery = !view.gallery; change(); }}>Gallery</button>
			{/if}
			<span class="phone">{snap.retention}</span>
		</div>
	</div>

	{#if snap.error}
		<p class="fail" role="alert">The page did not load: {snap.error.message}
			<button onclick={() => void live.reload()}>Load again</button>
		</p>
	{/if}
	<div class="split" id="artifact-list">
		<div class="pane">
			<div class="pane-head">
				<div class="line">
					<button aria-pressed={!view.grouped && view.column === 'created' && view.direction === 'descending'}
						onclick={() => order(false)}>Chronological (all repos)</button>
					<button aria-pressed={view.grouped} onclick={() => order(true)}>Group by repo</button>
					<span class="push">{snap.total} items</span>
				</div>
				<div class="line selection">
					{@render selectRows(snap.items, 'Select page')}
					{#if !archived}
						<button disabled={locked || !fresh?.size || filtered} aria-describedby={filtered ? 'all-hint' : undefined}
							onclick={allNew}>Select all new{fresh ? ' (' + fresh.size + ')' : ''}</button>
						{#if filtered}<span id="all-hint">Clear search and repo to select across all pages.</span>{/if}
					{/if}
				</div>
			</div>
			{@render pager()}
			{#each groups as [name, rows] (name)}
				{#if view.grouped}
					<div class="line group">
						<strong>{name || 'No repo'}</strong>
						{@render selectRows(rows, 'Select group on this page', name || 'No repo')}
					</div>
				{/if}
				<div class:gallery={view.gallery}>
					{#each rows as item (item.slug)}{@render row(item)}{/each}
				</div>
			{:else}
				<p class="empty">{filtered ? 'No artifact matches the filter.' : 'No artifacts in this list.'}</p>
			{/each}
			{@render pager()}
		</div>
		{#if current}
			<aside class="pane">{@render inspector(current)}</aside>
		{/if}
	</div>

	<dialog class="details" aria-label="Preview and details" bind:this={details} onclose={() => (showDetails = false)}>
		{#if current && showDetails}{@render inspector(current)}{/if}
	</dialog>

	{#if checked.size || busy || note || result}
		<div class="dock">
			<div role="status">
				{#if busy}Working…{/if}
				{#if note}<p>{note}</p>{/if}
				{#if result && !busy}
					{@const outcome = result}
					<div class="line" class:guarded={actionState.guarded}>
						<strong>{outcome.success.length} of {outcome.success.length + outcome.failed.length} {past[outcome.action]}</strong>
						{#if outcome.failed.length}
							{@const again = retryable(outcome).length}
							<span class="fail">{outcome.failed.length} failed</span>
							{#if again}<button disabled={locked} onclick={(event) => retry(outcome, event)}>Retry {again} failed</button>{/if}
						{/if}
						{#if undo && outcome.success.length}
							{@const reverse = undo}
							<button disabled={locked} onclick={() => start(reverse, outcome.success)}>
								Undo ({reverse} {outcome.success.length})
							</button>
						{/if}
						<button class="push" onclick={() => { actionState.result = undefined; note = ''; }}>Dismiss</button>
					</div>
					{#if outcome.failed.length}
						<ul class="failures">
							{#each outcome.failed as { item, code } (item.slug)}
								<li>{item.title} ({item.repo || 'No repo'}) · <code>{item.slug}</code> · <strong class="fail">{code}</strong>
									{#if code === 'UNKNOWN'} · The reply was lost. Check the list before retrying.{/if}
									{#if code === REPAIR_CODE} · An earlier replacement did not end. Repair it in a shell:
										<code>artifactr upload FILE --replace {item.slug}</code>{/if}
								</li>
							{/each}
						</ul>
					{/if}
				{:else if note && !checked.size}
					<button onclick={() => (note = '')}>Dismiss</button>
				{/if}
			</div>
			{#if checked.size}
				<div class="line picked">
					<strong>{checked.size} selected</strong> <span>{offPage} off page</span>
					<button class="push" onclick={clear}>Clear</button>
					<div class="line">
						{#if archived}
							<button disabled={locked} onclick={() => start('restore')}>Restore</button>
							<button disabled={locked} class="danger" onclick={(event) => start('delete', undefined, event)}>Delete…</button>
						{:else}
							<button disabled={locked || !unseen.length} class="mark" onclick={() => start('seen', unseen)}>Mark as seen ({unseen.length})</button>
							<button disabled={locked} class="primary" onclick={() => start('archive')}>Archive</button>
							<span>Archive first to delete.</span>
						{/if}
					</div>
				</div>
			{/if}
		</div>
	{/if}

	{#if pending.length}
		<dialog class="confirm" class:top aria-labelledby="confirm-title" bind:this={dialog}
			oncancel={cancel} onclose={cancel} onpointerdown={(event) => { if (event.target === dialog) cancel(); }}>
			<div class="confirm-box">
				<h2 id="confirm-title">Delete {pending.length} permanently?</h2>
				<strong class="fail">Warning: You cannot undo a deletion.</strong>
				<ul>
					{#each pending as item (item.slug)}
						<li>{item.title} · <strong>{item.repo || 'No repo'}</strong><br /><code>{item.slug}</code></li>
					{/each}
				</ul>
				<div class="line">
					<button onclick={cancel}>Cancel</button>
					<button class="danger push" onclick={confirm}>Delete {pending.length} permanently</button>
				</div>
			</div>
		</dialog>
	{/if}
</section>
