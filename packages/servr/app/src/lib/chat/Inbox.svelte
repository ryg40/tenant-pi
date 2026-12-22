<script lang="ts">
	// The Chatr inbox of the app: the page of render_inbox (chat_front.py) and the rules of chat-inbox.js, drawn from
	// the JSON read GET /api/v1/chat/terminals. Each waiting row with a question slot is peeked over its socket, one
	// socket at a time (sockets.ts); a Claude Code question gets an inline card that sends one answer per tap. The owner
	// rail (/static/chat-rail.js) and the push switch (/static/chat-push.js) load after the list is drawn, so the inbox
	// is usable before them. The open queue (oldest.ts) moves the page to the oldest open item under the pull hold.
	import { onMount, tick as painted, untrack } from 'svelte';
	import { staticUrl } from '../client/http.ts';
	import { getChatTerminals, type ChatTerminals, type ChatRow } from '../client/chat.ts';
	import PaneRail from './Rail.svelte';
	import type { Thread } from './thread.ts';
	import Sprite from './Sprite.svelte';
	import { autoReload, canChat, canScreen, Inbox, type AnswerNotice, type Unsent } from './inbox.ts';
	import type { OldestMover, QueueItem } from './oldest.ts';

	type LiveModule = typeof import('./live.ts');

	let { first }: { first: ChatTerminals } = $props();

	const RELOAD_AFTER_HIDDEN_MS = 30000;
	// The classic modules of the rail and the push switch, from /static/ at run time (not in the build).
	const RAIL_MODULE: string = '/static/chat-rail.js';
	const PUSH_MODULE: string = '/static/chat-push.js';
	const PUSH_LINES: Record<string, string> = {
		'host-off': 'Notifications: off on this host',
		blocked: 'Notifications: blocked in browser settings'
	};
	// The flags of the first answer: the rail, the push switch and the queue mount once for the page.
	const flags = untrack(() => first.flags);
	type Rail = { hasDraft: () => boolean; start: () => void; stop: () => void };
	let rail: Rail | null = null;

	// The sockets, the cards and the queue (live.ts) load after the list is drawn.
	let live = $state.raw<LiveModule | null>(null);
	let sockets: InstanceType<LiveModule['InboxSockets']> | null = null;
	const threads = new Map<string, Thread>();
	const sentRequests = new Set<string>();
	// One active thread, at most one previous receipt, and the serial inbox socket.
	let finishing: Thread | null = null;
	let active = $state.raw<Thread | null>(null);
	let module = $state.raw<typeof import('./Thread.svelte') | null>(null);
	let paneRail: PaneRail;
	let stage: HTMLDivElement;
	let screen = $state<ChatRow | null>(null);
	let screenModule = $state.raw<typeof import('./Screen.svelte') | null>(null);
	let screenFailed = $state(false);
	let threadFailed = $state(false);
	let railFailed = $state(false);
	let liveFailed = $state(false);
	let queueFailed = $state(false);
	let queueItems = $state.raw<QueueItem[] | null>(null);
	let generation = 0;
	let stopped = false;
	const inbox: Inbox = new Inbox(untrack(() => first), {
		threads,
		threadDraft: () => !!finishing || !!active?.held || inbox.rows().some((row) => canChat(row) && threads.get(row.address)?.held),
		allowQuestionAnswer: flags.allowQuestionAnswer,
		railDraft: () => rail?.hasDraft() === true,
		focused: () => document.activeElement?.matches?.('input, textarea, select, [contenteditable]') === true
	});

	let tick = $state(0);
	const now = <T,>(read: () => T): T => (tick, read());
	let pushLine = $state('');
	let oldestItem = $state<QueueItem | null>(null);
	let readError = $state('');
	let refreshing = $state(false);
	let hiddenSince: number | null = document.visibilityState === 'hidden' ? Date.now() : null;

	let mover = $state.raw<OldestMover | null>(null);
	let queue = $state.raw<{ start: () => void; close: () => void } | null>(null);

	const startLive = (mod: LiveModule) => {
		if (stopped || live) return;
		liveFailed = false;
		sockets = new mod.InboxSockets({ open: (url) => new WebSocket(url), sentRequests });
		inbox.attach({ sockets, CardState: mod.CardState });
		if (flags.queueEnabled) {
			mover = mod.createOldestMover({
				inbox: true,
				busy: () => inbox.sendsInFlight > 0 || !!active?.busy || !!finishing,
				held: () => inbox.hasUnsentChoice() || !!document.querySelector('.space-rail:modal') || !!screen,
				openHere: (item) => void openOldest(item),
				onQueue: (items) => {
					queueItems = items;
					queueFailed = !items && !document.hidden && !stopped;
					if (items && queueDiffers(items)) void reconcile(items);
				},
				show: (item) => (oldestItem = item)
			});
			if (typeof EventSource === 'function') queue = mod.followQueue(mover);
			else queueFailed = true;
		}
		live = mod;
		void inbox.hydrateAll();
		if (!document.hidden) queue?.start();
	};

	const loadLive = () => void import('./live.ts').then(startLive, () => liveFailed = true);

	// While the owner has an unsent choice, the page holds the pull (inbox.css), so a pull-down does not reload.
	const syncHold = () => {
		document.documentElement.toggleAttribute('data-chat-hold', inbox.hasUnsentChoice());
		mover?.check();
	};

	// Serial list reads. A late list or an old seek never changes a newer selection.
	let reading: Promise<void> | null = null;
	const refresh = async (seek = false) => {
		const before = generation;
		if (!reading) {
			const started = inbox.version;
			refreshing = true;
			reading = getChatTerminals({ delays: [] }).then((result) => {
				if (stopped || before !== generation) return;
				if (!result.ok) {
					readError = 'List read failed. The previous list may be stale.';
					return;
				}
				if (result.value.list.state !== 'ok' && inbox.data.list.state === 'ok') {
					readError = (result.value.list.state === 'missing' ? 'The chat bridge is missing.' : result.value.list.failure || 'List read failed.') + ' Showing a stale list.';
					return;
				}
				readError = '';
				inbox.replace(result.value, started);
				if (!inbox.selected && active) back();
				if (!result.value.flags.queueEnabled) queue?.close();
				if (!result.value.flags.railEnabled) rail?.stop();
				if (!result.value.flags.allowScreen) screen = null;
				void inbox.hydrateAll();
			}).finally(() => {
				reading = null;
				refreshing = false;
			});
		}
		await reading;
		if (!stopped && seek && before === generation) mover?.seek();
	};

	// The queue is a hint to read the list, never a grant. Compare both directions:
	// a pane can start waiting without being new, or disappear from the queue.
	function queueDiffers(items: QueueItem[]) {
		const waiting = new Set(items.flatMap((item) => item.type === 'pane' ? [item.address] : []));
		for (const row of inbox.rows()) {
			const queued = waiting.delete(row.address);
			if (inbox.view(row).waiting !== queued) return true;
		}
		return waiting.size !== 0;
	}
	async function reconcile(items: QueueItem[]) {
		// A list already in flight can predate this queue update.
		if (reading) await reading;
		if (!stopped && queueItems === items && queueDiffers(items)) await refresh();
	}

	// An automatic reload (back after RELOAD_AFTER_HIDDEN_MS hidden, a push tap) waits while the owner has an unsent
	// choice, then runs when that ends.
	const reload = autoReload(
		() => inbox.hasUnsentChoice(),
		(seek) => void refresh(seek)
	);
	const reloadList = (seek = false) => reload.request(seek);
	const retryPendingReload = () => {
		if (reload.pending()) setTimeout(reload.retry, 0);
	};

	const backAfterLongHide = () => {
		const since = hiddenSince;
		hiddenSince = null;
		return since !== null && Date.now() - since >= RELOAD_AFTER_HIDDEN_MS;
	};

	const focusStage = () => {
		paneRail.close();
		void painted().then(() => stage?.focus({ preventScroll: true }));
	};
	function leaveThread() {
		if (active?.busy) finishing = active;
		else active?.disconnect();
		active = null;
	}
	function back(owner = false) {
		++generation;
		leaveThread();
		inbox.select('');
		focusStage();
		if (owner) void painted().then(() => document.getElementById('owner-rail-slot')?.scrollIntoView());
		void inbox.hydrateAll();
	}
	async function open(row: ChatRow) {
		if (!canChat(row)) return;
		focusStage();
		if (active?.address === row.address) return;
		if (!inbox.select(row.address)) return;
		const ticket = ++generation;
		leaveThread();
		threadFailed = false;
		try {
			module ??= await import('./Thread.svelte');
		} catch {
			if (ticket === generation) threadFailed = true;
			return;
		}
		if (stopped || ticket !== generation || inbox.selected !== row.address) return;
		const thread = threads.get(row.address) ?? new module.Thread(row.address, {
			open: (path) => new WebSocket(path),
			allowAnswers: () => flags.allowQuestionAnswer && inbox.data.flags.allowQuestionAnswer,
			sentRequests,
			waiting: () => !!finishing,
			changed: () => {
				if (thread === finishing && !thread.busy) {
					finishing = null;
					thread.disconnect();
				} else if (active !== thread) return;
				else if (thread.shown) inbox.report(row.address, thread.shown.state, thread.shown.kind, thread.shown.snapshot.session);
				tick++;
				syncHold();
				retryPendingReload();
			}
		});
		threads.set(row.address, thread);
		active = thread;
		if (thread === finishing) {
			finishing = null;
			thread.syncCards();
			if (thread.shown) inbox.report(row.address, thread.shown.state, thread.shown.kind, thread.shown.snapshot.session);
		} else thread.connect();
	}
	function choose(event: MouseEvent, row: ChatRow) {
		if (event.button || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || !canChat(row)) return;
		event.preventDefault();
		void open(row);
	}
	async function showScreen(row: ChatRow) {
		if (!canScreen(row, inbox.data.flags.allowScreen) || !canChat(row)) return;
		paneRail.close();
		screen = row;
		screenFailed = false;
		try { screenModule ??= await import('./Screen.svelte'); }
		catch { screenFailed = true; }
	}
	async function openOldest(item: QueueItem) {
		if (!inbox.data.flags.queueEnabled) return;
		if (item.type === 'rail') {
			if (!inbox.data.flags.railEnabled) return;
			back(true);
			await painted();
			live?.revealItem(item);
			return;
		}
		const prior = inbox.rows().find((row) => row.address === item.address);
		const before = generation;
		const held = inbox.hasUnsentChoice();
		if (!prior || !inbox.view(prior).waiting || (queueItems && queueDiffers(queueItems))) await refresh();
		if (stopped || before !== generation || !inbox.data.flags.queueEnabled || mover?.target()?.key !== item.key) return;
		if (!held && inbox.hasUnsentChoice()) return mover?.seek();
		inbox.showWaiting(item, held, open, async (row) => {
			back();
			await painted();
			if (row) live?.revealItem(item);
			else readError = 'The waiting pane is not on this list.';
		});
	}

	const loadRail = async () => {
		const slot = document.getElementById('owner-rail-slot');
		if (!flags.railEnabled || !slot || rail) return;
		try {
			const mod = await import(/* @vite-ignore */ staticUrl(RAIL_MODULE));
			if (stopped || !inbox.data.flags.railEnabled) return;
			railFailed = false;
			rail = mod.mountOwnerRail(slot, {
				onDraftChange: (hasDraft: boolean) => {
					syncHold();
					if (!hasDraft) retryPendingReload();
				}
			});
		} catch (err) {
			railFailed = true;
		}
	};

	const loadPush = async () => {
		if (!flags.allowPush) return;
		try {
			const mod = await import(/* @vite-ignore */ staticUrl(PUSH_MODULE));
			if (stopped || !inbox.data.flags.allowPush) return;
			mod.mountPushControl(document.getElementById('push-control'), {
				onState: (state: string | null) => (pushLine = (state && PUSH_LINES[state]) || '')
			});
		} catch (err) {
			pushLine = 'Notifications unavailable.';
		}
	};

	onMount(() => {
		const off = inbox.subscribe(() => {
			// A list change or a late inbox receipt can change access to the open question.
			active?.syncCards();
			tick += 1;
			syncHold();
			retryPendingReload();
		});
		const onFocusOut = () => setTimeout(syncHold, 0);
		const onVisibility = () => {
			if (document.visibilityState === 'hidden') {
				hiddenSince ??= Date.now();
				queue?.close();
				return;
			}
			if (backAfterLongHide()) {
				reloadList(true);
				mover?.back();
			}
			if (inbox.data.flags.queueEnabled) queue?.start();
		};
		const onMessage = (event: MessageEvent) => {
			if ((event.data as { type?: unknown } | null)?.type === 'chat.oldest') reloadList(true);
		};
		const onPageHide = () => {
			hiddenSince ??= Date.now();
			stopped = true;
			++generation;
			active?.disconnect();
			finishing?.disconnect();
			finishing = null;
			sockets?.stop();
			rail?.stop();
			queue?.close();
		};
		const onPageShow = (event: PageTransitionEvent) => {
			if (!event.persisted) return;
			stopped = false;
			active?.connect();
			if (!live) loadLive();
			sockets?.resume();
			if (backAfterLongHide()) reloadList(true);
			if (rail && inbox.data.flags.railEnabled) rail.start();
			else void loadRail();
			void inbox.hydrateAll();
			if (inbox.data.flags.queueEnabled) queue?.start();
		};
		for (const type of ['click', 'input', 'focusin'] as const) document.addEventListener(type, syncHold);
		document.addEventListener('focusout', onFocusOut);
		document.addEventListener('click', retryPendingReload);
		document.addEventListener('focusout', retryPendingReload);
		document.addEventListener('visibilitychange', onVisibility);
		navigator.serviceWorker?.addEventListener('message', onMessage);
		window.addEventListener('pagehide', onPageHide);
		window.addEventListener('pageshow', onPageShow);

		void loadPush();
		requestAnimationFrame(() =>
			setTimeout(() => {
				loadLive();
				void loadRail();
			}, 0)
		);
		return () => {
			off();
			for (const type of ['click', 'input', 'focusin'] as const) document.removeEventListener(type, syncHold);
			document.removeEventListener('focusout', onFocusOut);
			document.removeEventListener('click', retryPendingReload);
			document.removeEventListener('focusout', retryPendingReload);
			document.removeEventListener('visibilitychange', onVisibility);
			navigator.serviceWorker?.removeEventListener('message', onMessage);
			window.removeEventListener('pagehide', onPageHide);
			window.removeEventListener('pageshow', onPageShow);
			onPageHide();
			document.documentElement.removeAttribute('data-chat-hold');
		};
	});

	const data = $derived(now(() => inbox.data));
	const blocks = $derived(now(() => inbox.blocks()));
	const list = $derived(data.list);
	const selected = $derived(now(() => inbox.selected));
	const group = $derived(blocks.find((block) => block.rows.some(({ row }) => row.address === selected)));
	const selectedView = $derived(group?.rows.find(({ row }) => row.address === selected));
	const pane = $derived(selectedView?.row);
	const missing = $derived(now(() => inbox.missing));
	const problem = $derived(readError || (list.state === 'missing' ? 'The chat bridge is missing.' :
		list.state === 'failed' ? list.failure || 'Cannot read the pane list.' :
		list.refreshFailed ? 'Refresh failed. This list is stale.' :
		!refreshing && queueItems && now(() => queueDiffers(queueItems!)) ? 'The waiting list may be stale.' : ''));
	const ageLine = $derived(
		list.age ? `${list.state === 'ok' ? 'List updated' : 'List check failed'} ${list.age.text} (${list.age.at})${list.age.refreshing ? ' · refreshing' : ''}` : ''
	);
	const failureParts = $derived.by(() => {
		const words = list.failure ?? '';
		const mark = list.code ? ` (${list.code})` : '';
		const at = mark ? words.indexOf(mark) : -1;
		return at >= 0 ? { before: words.slice(0, at), code: list.code, after: words.slice(at + mark.length) } : { before: words, code: null, after: '' };
	});
</script>

{#snippet receipts(address: string, notices: AnswerNotice[], session?: unknown)}
	{#each notices as notice, index}
		{#if session === undefined || session === notice.session}
			<p class="q-status" role="status" data-tone={notice.tone}>
				Earlier response to {address}: {notice.words}
				<button class="bevel" type="button" onclick={() => inbox.dismiss(address, index)}>Dismiss</button>
			</p>
		{/if}
	{/each}
{/snippet}

{#snippet texts(address: string, unsent: Unsent[])}
	{#each unsent as { label, words, forget }}
		<p class="q-status" role="status" data-tone="warn">
			{label} to {address}: {words} <button class="bevel" type="button" onclick={() => { forget(); inbox.changed(); }}>Dismiss</button>
		</p>
	{/each}
{/snippet}

<div
	id="chat"
	class="chat chat-inbox-view split"
	data-host-name={data.host.name}
	data-rail-enabled={String(flags.railEnabled)}
	data-allow-question-answer={String(flags.allowQuestionAnswer)}
	data-queue={String(flags.queueEnabled)}
>
	<Sprite />
	<PaneRail bind:this={paneRail} {data} {blocks} {selected} queue={queueItems} {refreshing} {problem}
		refresh={() => void refresh()} select={open} screen={showScreen} owner={() => back(true)}
		oldest={() => mover?.tap()} {pushLine} {loadPush} />
	<div class="stage" tabindex="-1" bind:this={stage}>
	{#snippet navigation()}
		<button class="bevel menu" aria-label="Open conversations" onclick={() => paneRail.show()}><svg class="i" aria-hidden="true"><use href="#menu" /></svg></button>
		{#if selected}
			<button class="bevel" aria-label="Back to inbox" title="Back to inbox" onclick={() => back()}><svg class="i" aria-hidden="true"><use href="#back" /></svg></button>
		{/if}
	{/snippet}
	{#if !selected}
		<header class="conversation-head">{@render navigation()}<b>Inbox</b><span class="crumb">{data.host.name}</span></header>
	{/if}
	{#if mover && live}
		<p id="oldest-line" class="oldest-line" role="status" hidden={!oldestItem}>
			<button type="button" onclick={() => mover?.tap()}>{oldestItem ? live.LINE_WORDS[oldestItem.type] : ''}</button>
		</p>
	{/if}
	{#if liveFailed}<p class="inbox-notice" role="alert">Cannot load live cards. <button class="bevel" onclick={loadLive}>Retry</button></p>{/if}
	{#if queueFailed && data.flags.queueEnabled}
		<p class="inbox-notice" role="alert">The queue is unavailable. {#if queue}<button class="bevel" onclick={() => { queue?.close(); queue?.start(); }}>Retry</button>
			{:else}Use a browser that supports EventSource.{/if}</p>
	{/if}
	{#if problem}
		<p class="inbox-notice inbox-refresh-error" role="alert">{problem} <button class="bevel" onclick={() => void refresh()}>Retry</button></p>
	{/if}
	{#if pane}
		{#if module && active}
			{#key active}
				<module.default thread={active} revision={tick} row={pane} group={group?.label ?? ''} {navigation}
					screen={canScreen(pane, data.flags.allowScreen) ? () => showScreen(pane!) : undefined}>
					{#snippet answers(session: unknown)}
						{@render receipts(selected, selectedView?.notices ?? [], session)}
					{/snippet}
				</module.default>
			{/key}
		{:else}
			<header class="conversation-head">{@render navigation()}{pane.name}</header>
			{#if threadFailed}<p class="inbox-notice">Cannot load the conversation. <button class="bevel" onclick={() => open(pane!)}>Retry</button></p>{/if}
		{/if}
	{/if}
	<div class="screen-body" hidden={!!selected}>
		<div class="col inbox-pad">
			{#each missing as { address, notices, unsent }}{@render receipts(address, notices)}{@render texts(address, unsent)}{/each}
			{#if railFailed}<p class="inbox-notice">Cannot load owner tasks. <button class="bevel" onclick={loadRail}>Retry</button></p>{/if}
			{#if data.flags.railEnabled}
				<section
					id="owner-rail-slot"
					class="owner-rail-slot"
					data-rail-ws="/chat/rail/ws"
					data-rail-enabled="true"
					data-rail-host={flags.railHost ?? undefined}
					aria-label="Owner decisions"
				>
					<div class="owner-rail-status" role="status"><span class="owner-rail-label">Owner tasks: none</span></div>
				</section>
			{:else}
				<section id="owner-rail-slot" class="owner-rail-slot" data-rail-ws="/chat/rail/ws" data-rail-enabled="false" aria-label="Owner decisions" hidden></section>
			{/if}
			{#if list.age}
				<p id="inbox-age" class="inbox-age" data-age-seconds={list.age.seconds} data-fetched-at={list.age.at}>{ageLine}</p>
			{/if}
			{#if list.state === 'missing'}
				<div class="inbox-notice">
					<p id="missing">
						The Herdr chat bridge is not installed. The command <code>scripts/mods-local install --with-chat-bridge</code> of the Herdr
						app (the repository <code>tenant-herdr</code>) writes the launcher <code>herdr-chat-bridge</code>.
					</p>
				</div>
			{:else if list.state === 'failed'}
				<p id="failure" class="inbox-notice">
					{failureParts.before}{#if failureParts.code}&#32;(<code>{failureParts.code}</code>){/if}{failureParts.after}
				</p>
			{:else if blocks.length === 0}
				<p class="inbox-empty">No terminal of the Herdr app runs an agent on this host.</p>
			{:else}
				{#each blocks as block (block.key)}
					<section
						class={block.machine ? 'space-block remote-machine-block' : 'space-block'}
						data-machine={block.machine ?? undefined}
						aria-label={block.machine ? `Machine ${block.label}` : `Space ${block.label}`}
					>
						<div class="space-head">
							<svg class="i" aria-hidden="true"><use href={block.machine ? '#term' : '#folder'} /></svg><span>{block.label}</span><span
								class="space-meta">{block.meta}</span
							>
						</div>
						<div class="pane-list">
							{#each block.rows as view (view.row.address)}
								{@const row = view.row}
								<article
									class={[
										'pane-row',
										view.waiting && 'is-waiting',
										row.linked && 'is-linked',
										view.expanded && 'expanded'
									]}
									data-address={row.address}
									data-state={view.state}
									data-chat={row.chat}
									data-machine={row.machine ?? undefined}
								>
									<div class="pane-top">
										<div class="pane-head">
											{#if row.nameHref && (canChat(row) || canScreen(row, data.flags.allowScreen))}<a class="pane-name pane-link" href={row.nameHref} target={canChat(row) ? undefined : '_blank'} rel="noopener" data-sveltekit-reload onclick={(event) => choose(event, row)}>{row.name}</a>{:else}<span class="pane-name"
													>{row.name}</span
												>{/if}{#if row.machine}<span class="host-pill">{row.machine}</span>{/if}{#each view.pills as pill, index (index)}<span
													class="state-pill {pill.tone}">{pill.label}</span
												>{/each}
										</div>
										{#if row.screenHref && canScreen(row, data.flags.allowScreen)}<a class="pane-screen-link" href={row.screenHref} target="_blank" rel="noopener" data-sveltekit-reload>Screen</a>{/if}
									</div>
									{#if row.message}<p class="pane-msg">{row.message}</p>{/if}
									{#if view.slot.kind !== 'none'}
										<div
											class="inbox-q-slot"
											data-q-slot={row.slot?.peek ? row.address : undefined}
											data-thread-href={row.slot?.peek ? (row.slot.link?.href ?? '') : undefined}
										>
											{#if view.slot.kind === 'fallback'}
												<div class="inbox-q-fallback">
													<span class="inbox-q-badge">{view.slot.badge}</span>{#if view.slot.link && (canChat(row) || canScreen(row, data.flags.allowScreen))}<a class="q-thread-link" href={view.slot.link.href} target={canChat(row) ? undefined : '_blank'} rel="noopener" onclick={(event) => choose(event, row)}
															>{view.slot.link.words} <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
														>{/if}
												</div>
											{:else if view.slot.kind === 'card'}
												{#if live}{#key view.slot.card}<live.QuestionCard card={view.slot.card} openThread={(event) => choose(event, row)} />{/key}{/if}
											{:else if view.slot.kind === 'answered'}
												<div class="q-answered-inline">
													<span class="q-answered-text">{view.slot.words}</span>{#if view.slot.href}<a class="q-thread-link" href={view.slot.href} onclick={(event) => choose(event, row)}
															>Open thread <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
														>{/if}
												</div>
											{:else if view.slot.kind === 'plain'}
												{#if inbox.failedPeeks.has(view.slot)}
													<span role="status">Cannot read the question.</span>
													<button class="bevel" onclick={() => inbox.retryPeek(row)}>Retry</button>
												{/if}
												{#if view.slot.href}
													<a class="q-thread-link q-thread-link-plain" href={view.slot.href} onclick={(event) => choose(event, row)}
														>Open thread <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
													>
												{/if}
											{/if}
										</div>
									{/if}
									{@render receipts(row.address, view.notices)}
									{@render texts(row.address, view.unsent)}
								</article>
							{/each}
						</div>
					</section>
				{/each}
			{/if}
		</div>
	</div>
	{#if screen && data.flags.allowScreen}
		{#if screenModule}
			<screenModule.default address={screen.address} close={() => { screen = null; syncHold(); }} />
		{:else if screenFailed}
			<p class="inbox-notice">Cannot load the screen. <button class="bevel" onclick={() => showScreen(screen!)}>Retry</button>
				<button class="bevel" onclick={() => screen = null}>Dismiss</button></p>
		{/if}
	{/if}
	</div>
</div>
