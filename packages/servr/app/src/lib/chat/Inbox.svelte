<script lang="ts">
	// The Chatr inbox of the app: the page of render_inbox (chat_front.py) and the rules of chat-inbox.js, drawn from
	// the JSON read GET /api/v1/chat/terminals. Each waiting row with a question slot is peeked over its socket, one
	// socket at a time (sockets.ts); a Claude Code question gets an inline card that sends one answer per tap. The owner
	// rail (/static/chat-rail.js) and the push switch (/static/chat-push.js) load after the list is drawn, so the inbox
	// is usable before them. The open queue (oldest.ts) moves the page to the oldest open item under the pull hold.
	import { onMount } from 'svelte';
	import { staticUrl } from '../client/http.ts';
	import { getChatTerminals, type ChatTerminals } from '../client/chat.ts';
	import HeadControls from './HeadControls.svelte';
	import Sprite from './Sprite.svelte';
	import { autoReload, Inbox } from './inbox.ts';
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
	const flags = first.flags;
	type Rail = { hasDraft: () => boolean; start: () => void; stop: () => void };
	let rail: Rail | null = null;

	// The sockets, the cards and the queue (live.ts) load after the list is drawn.
	let live = $state.raw<LiveModule | null>(null);
	let sockets: InstanceType<LiveModule['InboxSockets']> | null = null;
	const inbox = new Inbox(first, {
		allowQuestionAnswer: flags.allowQuestionAnswer,
		railDraft: () => rail?.hasDraft() === true,
		focused: () => document.activeElement?.matches?.('input, textarea, select, [contenteditable]') === true
	});

	let tick = $state(0);
	const now = <T,>(read: () => T): T => (tick, read());
	let pushLine = $state('');
	let oldestItem = $state<QueueItem | null>(null);
	let refreshFailed = $state(false);

	let refreshing = false;
	let hiddenSince: number | null = document.visibilityState === 'hidden' ? Date.now() : null;

	let mover = $state.raw<OldestMover | null>(null);
	let queue: { start: () => void; close: () => void } | null = null;

	const startLive = (mod: LiveModule) => {
		sockets = new mod.InboxSockets({ open: (url) => new WebSocket(url) });
		inbox.attach({ sockets, CardState: mod.CardState });
		if (flags.queueEnabled) {
			mover = mod.createOldestMover({
				inbox: true,
				busy: () => inbox.sendsInFlight > 0,
				held: () => inbox.hasUnsentChoice(),
				revealInPlace: (item) => void revealInPlace(item),
				reveal: (item) => mod.revealItem(item),
				go: (href) => location.assign(href),
				show: (item) => (oldestItem = item)
			});
			if (typeof EventSource === 'function') queue = mod.followQueue(mover);
		}
		live = mod;
		void inbox.hydrateAll();
		if (!document.hidden) queue?.start();
	};

	// While the owner has an unsent choice, the page holds the pull (inbox.css), so a pull-down does not reload.
	const syncHold = () => {
		document.documentElement.toggleAttribute('data-chat-hold', inbox.hasUnsentChoice());
		mover?.check();
	};

	// A new answer of the read. A card with an unsent pick stays (Inbox.replace); each other waiting row is peeked again.
	const refresh = async (seek = false) => {
		if (refreshing) return;
		refreshing = true;
		try {
			const result = await getChatTerminals({ delays: [] });
			refreshFailed = !result.ok;
			if (result.ok) {
				inbox.replace(result.value);
				void inbox.hydrateAll();
			}
		} finally {
			refreshing = false;
		}
		if (seek) mover?.seek();
	};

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

	// A tap on the line of the queue while the owner has an unsent choice: show the oldest item here, with no move. A
	// pane row that is not waiting on this page comes fresh from the read (freshRow of chat-inbox.js).
	const revealInPlace = async (item: QueueItem) => {
		if (item.type !== 'pane') {
			live?.revealItem(item);
			return;
		}
		const selector = `.pane-row[data-address="${CSS.escape(item.address)}"]`;
		if (!document.querySelector(selector)?.classList.contains('is-waiting')) {
			const result = await getChatTerminals({ delays: [] });
			if (result.ok && inbox.putRow(result.value, item.address)) {
				const row = inbox.rows().find((candidate) => candidate.address === item.address);
				if (row?.slot?.peek) void inbox.hydrate(row);
			}
		}
		setTimeout(() => document.querySelector(selector)?.scrollIntoView({ block: 'center' }), 0);
	};

	const loadRail = async () => {
		const slot = document.getElementById('owner-rail-slot');
		if (!flags.railEnabled || !slot || rail) return;
		try {
			const mod = await import(/* @vite-ignore */ staticUrl(RAIL_MODULE));
			rail = mod.mountOwnerRail(slot, {
				onDraftChange: (hasDraft: boolean) => {
					syncHold();
					if (!hasDraft) retryPendingReload();
				}
			});
		} catch (err) {
			console.error('owner-rail: failed to load:', err);
		}
	};

	const loadPush = async () => {
		if (!flags.allowPush) return;
		try {
			const mod = await import(/* @vite-ignore */ staticUrl(PUSH_MODULE));
			mod.mountPushControl(document.getElementById('push-control'), {
				onState: (state: string | null) => (pushLine = (state && PUSH_LINES[state]) || '')
			});
		} catch (err) {
			console.error('push: failed to load:', err);
		}
	};

	onMount(() => {
		const off = inbox.subscribe(() => {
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
			queue?.start();
		};
		const onMessage = (event: MessageEvent) => {
			if ((event.data as { type?: unknown } | null)?.type === 'chat.oldest') reloadList(true);
		};
		const onPageHide = () => {
			hiddenSince ??= Date.now();
			sockets?.stop();
			rail?.stop();
			queue?.close();
		};
		const onPageShow = (event: PageTransitionEvent) => {
			if (!event.persisted) return;
			sockets?.resume();
			if (backAfterLongHide()) reloadList(true);
			if (rail) rail.start();
			else void loadRail();
			void inbox.hydrateAll();
			queue?.start();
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
				void import('./live.ts').then(startLive, (err) => console.error('chat: failed to load:', err));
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
		};
	});

	const data = $derived(now(() => inbox.data));
	const blocks = $derived(now(() => inbox.blocks()));
	const list = $derived(data.list);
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

<div
	id="chat"
	class="chat chat-inbox-view"
	data-host-name={data.host.name}
	data-rail-enabled={String(flags.railEnabled)}
	data-allow-question-answer={String(flags.allowQuestionAnswer)}
	data-queue={String(flags.queueEnabled)}
>
	<Sprite />
	<header class="head app-head">
		<span class="host-mark" aria-hidden="true"><svg><use href="#sprig" /></svg></span>
		<h2 class="host-title">{data.host.name}</h2>
		<span class="live-dot" title="Local host" aria-hidden="true"></span>
		<span class="gap"></span>
		<button id="inbox-refresh" class="icon-btn" type="button" aria-label="Refresh pane list" title="Refresh" onclick={() => void refresh()}
			><svg class="i" aria-hidden="true"><use href="#again" /></svg></button
		>
		<HeadControls includePush={flags.allowPush} />
	</header>
	{#if mover && live}
		<p id="oldest-line" class="oldest-line" role="status" hidden={!oldestItem}>
			<button type="button" onclick={() => mover?.tap()}>{oldestItem ? live.LINE_WORDS[oldestItem.type] : ''}</button>
		</p>
	{/if}
	{#if flags.allowPush}
		<p id="push-line" class="push-line" role="status" hidden={!pushLine}>{pushLine}</p>
	{/if}
	<div class="screen-body">
		<div class="col inbox-pad">
			{#if flags.railEnabled}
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
				{#if list.state === 'ok' && list.refreshFailed}
					<p id="inbox-refresh-error" class="inbox-notice inbox-refresh-error" role="status">
						Refresh failed; showing the last list ({list.age.text}). Load the page again.
					</p>
				{/if}
			{/if}
			{#if refreshFailed}
				<p class="inbox-notice inbox-refresh-error" role="status">The list could not be read again; it shows the last answer.</p>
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
											{#if row.nameHref}<a class="pane-name pane-link" href={row.nameHref}>{row.name}</a>{:else}<span class="pane-name"
													>{row.name}</span
												>{/if}{#if row.machine}<span class="host-pill">{row.machine}</span>{/if}{#each view.pills as pill, index (index)}<span
													class="state-pill {pill.tone}">{pill.label}</span
												>{/each}
										</div>
										{#if row.screenHref}<a class="pane-screen-link" href={row.screenHref}>Screen</a>{/if}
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
													<span class="inbox-q-badge">{view.slot.badge}</span>{#if view.slot.link}<a class="q-thread-link" href={view.slot.link.href}
															>{view.slot.link.words} <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
														>{/if}
												</div>
											{:else if view.slot.kind === 'card'}
												{#if live}{#key view.slot.card}<live.QuestionCard card={view.slot.card} />{/key}{/if}
											{:else if view.slot.kind === 'answered'}
												<div class="q-answered-inline">
													<span class="q-answered-text">{view.slot.words}</span>{#if view.slot.href}<a class="q-thread-link" href={view.slot.href}
															>Open thread <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
														>{/if}
												</div>
											{:else if view.slot.kind === 'plain' && view.slot.href}
												<a class="q-thread-link q-thread-link-plain" href={view.slot.href}
													>Open thread <svg class="i" aria-hidden="true"><use href="#chev" /></svg></a
												>
											{/if}
										</div>
									{/if}
									{#each view.notices as notice, index}
										<p class="q-status" role="status" data-tone={notice.tone}>
											Earlier response: {notice.words}
											<button type="button" onclick={() => inbox.dismiss(row.address, index)}>Dismiss</button>
										</p>
									{/each}
								</article>
							{/each}
						</div>
					</section>
				{/each}
			{/if}
			{#if data.host.otherHost}
				<a class="host-link" href={data.host.otherHost.url} target="_blank" rel="noopener noreferrer"
					><span class="other-host-mark" aria-hidden="true"><svg><use href="#sprig" /></svg></span><span class="host-link-text"
						><b>Panes on {data.host.otherHost.name}</b><small>Opens {data.host.otherHost.name} in its own window</small></span
					><svg class="i ext-ico" aria-hidden="true"><use href="#ext" /></svg></a
				>
			{/if}
		</div>
	</div>
</div>
