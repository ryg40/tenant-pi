<script lang="ts">
	import { onMount, tick } from 'svelte';
	import HeadControls from './HeadControls.svelte';
	import Copy from './Copy.svelte';
	import { ageOf, canChat, canScreen, type BlockView, type RowView } from './inbox.ts';
	import type { ChatTerminals, ChatRow } from '../client/chat.ts';
	import type { QueueItem } from './oldest.ts';

	let { data, blocks, selected, queue, oldest, owner, refresh, refreshing, problem, select, screen, pushLine, loadPush }: {
		data: ChatTerminals; blocks: BlockView[]; selected: string; queue: QueueItem[] | null;
		oldest: () => void; owner: () => void; refresh: () => void; refreshing: boolean; problem: string;
		select: (row: ChatRow) => void; screen: (row: ChatRow) => void; pushLine: string; loadPush: () => void;
	} = $props();

	let dialog: HTMLDialogElement;
	let input = $state<HTMLInputElement>();
	let foldButton = $state<HTMLButtonElement>();
	let folded = $state(false);
	let narrow = $state(false);
	let filter = $state('');
	// The time of the row ages. A new list and each half minute set it.
	let now = $state(Date.now());
	$effect(() => {
		data;
		now = Date.now();
	});
	// The fold of each group, by its space or machine (`foldKey`). At each load "Other" (panes without a space, mostly
	// plain shells) is folded and each other group is open. A click keeps its state until the next load, over a refresh
	// and each new list. A filter text opens each group with a match and keeps the state: without the text, each group
	// has its state back. A click during a filter counts only until the filter is empty.
	let opened = $state<Record<string, boolean>>({});
	let searchOpened = $state<Record<string, boolean>>({});
	const foldKey = (block: BlockView) => block.machine ? 'machine:' + block.machine : block.other ? 'other' : 'space:' + block.label;
	const search = $derived(filter.trim().toLowerCase());
	$effect.pre(() => {
		if (!search) searchOpened = {};
	});
	const compact = $derived(folded && !narrow);
	const visible = $derived.by(() => {
		return blocks.map((block) => ({
			...block, rows: block.rows.filter(({ row }) => [row.name, row.address, block.label, row.machine]
				.some((value) => value?.toLowerCase().includes(search)))
		})).filter((block) => block.rows.length);
	});
	const panes = $derived(queue?.filter((item) => item.type === 'pane'));
	const tasks = $derived(queue?.filter((item) => item.type === 'rail'));
	const flags = $derived(data.flags);
	const age = $derived(data.list.age);
	const mark = (view: RowView) => {
		if (view.waiting) {
			const kind = view.kind ?? panes?.find((item) => item.address === view.row.address)?.kind;
			return { icon: 'wait', label: kind === 'permission' ? 'PERM' : kind === 'auth' ? 'AUTH' : 'WAIT' };
		}
		if (view.state === 'working') return { icon: 'arc', label: 'RUN' };
		if (view.state === 'error') return { icon: 'err', label: 'ERR' };
		return { icon: 'idle', label: view.state === 'none' ? '' : view.pills[0]?.label || view.state };
	};

	export function show() { if (narrow && !dialog.open) dialog.showModal(); }
	export function close() { if (narrow && dialog.open) dialog.close(); }
	function fold(search = false) {
		folded = !folded;
		void tick().then(() => (search ? input : foldButton)?.focus());
	}
	onMount(() => {
		const mobile = matchMedia('(max-width: 720px)');
		function layout() {
			dialog.close();
			narrow = mobile.matches;
			if (!narrow) dialog.open = true;
		}
		layout();
		mobile.addEventListener('change', layout);
		const clock = setInterval(() => (now = Date.now()), 30000);
		return () => {
			clearInterval(clock);
			mobile.removeEventListener('change', layout);
		};
	});
</script>

{#snippet icon(name: string)}
	<svg class="i" aria-hidden="true"><use href={'#' + name} /></svg>
{/snippet}

<dialog class="space-rail" class:compact bind:this={dialog} aria-label="Conversations"
	onpointerdown={(event) => {
		if (event.target === dialog && event.clientX >= dialog.getBoundingClientRect().right) {
			event.preventDefault();
			close();
		}
	}}>
	<div class="rail-head">
		{#if !compact}
			<span class="sprig">{@render icon('sprig')}</span><b>Commandr</b>
			<span class="rail-host" title={data.host.name}>{data.host.name}</span>
		{/if}
		{#if narrow}
			<button class="bevel" aria-label="Close conversations" onclick={close}>{@render icon('close')}</button>
		{:else}
			<button class="bevel" bind:this={foldButton} aria-label={compact ? 'Expand rail' : 'Fold rail'} onclick={() => fold()}>
				{@render icon('fold')}
			</button>
		{/if}
	</div>
	{#if compact}
		<button class="rail-action" aria-label="Filter conversations" onclick={() => fold(true)}>{@render icon('find')}</button>
	{:else}
		<label class="filter">{@render icon('find')}<input bind:this={input} type="search" aria-label="Filter conversations" placeholder="Filter conversations" bind:value={filter} /></label>
	{/if}
	{#if flags.queueEnabled}
		<button class="rail-action bevel" aria-label="Oldest waiting" title="Oldest waiting" onclick={oldest} disabled={!queue?.length}>
			{@render icon('clock')}{#if !compact}Oldest waiting{/if}
			{#if panes}<span class="badge" aria-label={panes.length + ' waiting panes'}>{panes.length}</span>{/if}
		</button>
	{/if}
	{#if flags.railEnabled}
		<button class="rail-action" aria-label="Owner tasks" title="Owner tasks" onclick={owner}>
			{@render icon('tasks')}{#if !compact}Owner tasks{/if}
			{#if tasks}<span class="badge" aria-label={tasks.length + ' owner tasks'}>{tasks.length}</span>{/if}
		</button>
	{/if}
	<button id="inbox-refresh" class="rail-action" aria-label="Refresh list" title="Refresh list" onclick={refresh} disabled={refreshing}>
		{@render icon('again')}{#if !compact}Refresh list <span class="list-age" title={age?.at}>{refreshing || age?.refreshing ? 'Refreshing' : age?.text ?? ''}</span>{/if}
	</button>
	{#if compact}
		{#if problem}<button class="rail-action" aria-label={problem} title={problem} onclick={() => fold()}>{@render icon('err')}</button>{/if}
	{:else}
		{#if problem}<p class="rail-problem" role="alert">{problem} <button class="bevel" onclick={refresh}>Retry</button></p>{/if}
		<div class="rail-groups">
			{#if data.list.state === 'ok' && !visible.length}
				<p>{blocks.length ? 'No matches.' : 'No active agent terminals.'}</p>
			{/if}
			{#each visible as block (block.key)}
				{@const waiting = block.rows.filter((view) => view.waiting).length}
				<details class="rail-block" bind:open={() => search ? searchOpened[foldKey(block)] ?? true : opened[foldKey(block)] ?? !block.other,
					(open) => { (search ? searchOpened : opened)[foldKey(block)] = open; }}>
					<summary>
						{@render icon(block.machine ? 'term' : 'folder')}
						<span>{block.machine ? 'Remote · ' : ''}{block.label}</span>
						<small class:waiting>{waiting ? waiting + ' wait · ' : ''}{block.rows.length}</small>
					</summary>
					{#each block.rows as view (view.row.address)}
						{@const row = view.row}
						{@const chat = canChat(row)}
						{@const allowed = canScreen(row, flags.allowScreen)}
						{@const href = chat ? row.nameHref : allowed ? row.screenHref : null}
						{@const state = mark(view)}
						{@const current = row.address === selected}
						{@const badge = view.slot.kind === 'fallback' ? view.slot.badge : ''}
						{@const changed = ageOf(row.updatedAt, now)}
						{@const hint = [row.name, row.address, row.message, badge, changed && 'changed ' + (changed === 'now' ? changed : changed + ' ago')].filter(Boolean).join(' · ')}
						<div class="rail-pane" class:linked={row.linked} class:waiting={view.waiting} class:current data-state={view.state} data-pane={row.address}>
							{#snippet description()}
								{#if !chat}{@render icon('none')}{/if}
								{#if chat || view.waiting || view.state === 'working' || view.state === 'error'}{@render icon(state.icon)}{/if}
								<span class="rail-name">{row.name}</span>
								<span class="rail-meta">
									{#if current}<span>OPEN</span>{/if}
									{#if !chat}<span>{allowed ? 'Screen' : 'No chat'}</span>{/if}
									{#if state.label}<span class="state-tag" data-state={view.state}>{state.label}</span>{/if}
									{#if changed}<span class="row-age">{changed}</span>{/if}
									<span class="address">{row.machine ? row.address.split('/').at(-1) : row.address}</span>
								</span>
							{/snippet}
							{#if href}
								<a class="rail-link" {href} title={hint} aria-label={[hint, state.label].filter(Boolean).join(' · ')} aria-current={current ? 'page' : undefined}
									data-sveltekit-reload target={chat ? undefined : '_blank'} rel="noopener"
									onclick={(event) => {
										if (event.button || event.metaKey || event.shiftKey || event.ctrlKey || event.altKey) return;
										if (chat) { event.preventDefault(); select(row); } else close();
									}}>{@render description()}</a>
							{:else}
								<span class="rail-link" title={hint}>{@render description()}</span>
							{/if}
							<div class="row-actions">
								{#if allowed}
									{#if chat}<button class="bevel" aria-label="Screen" title="Screen" onclick={() => screen(row)}>{@render icon('term')}</button>
									{:else}<a class="bevel" aria-label="Screen" title="Screen" href={row.screenHref} target="_blank" rel="noopener" data-sveltekit-reload>{@render icon('term')}</a>{/if}
								{/if}
								<Copy value={row.address} label="Copy address" compact />
							</div>
						</div>
					{/each}
				</details>
			{/each}
		</div>
	{/if}
	<footer>
		{#if !compact && data.host.otherHost}
			<a class="bevel host-link" href={data.host.otherHost.url} target="_blank" rel="noopener noreferrer">
				{@render icon('term')}Panes on {data.host.otherHost.name} {@render icon('ext')}
			</a>
		{/if}
		{#if !compact && pushLine}<div class="push-line" role="status">{pushLine}
			{#if pushLine === 'Notifications unavailable.'}<button class="bevel" onclick={loadPush}>Retry</button>{/if}
		</div>{/if}
		<div class="rail-controls"><HeadControls includePush={flags.allowPush} /></div>
	</footer>
</dialog>
