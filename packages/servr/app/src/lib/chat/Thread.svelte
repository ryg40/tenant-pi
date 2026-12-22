<script module lang="ts">
	export { Thread } from './thread.ts';
</script>

<script lang="ts">
	import { onMount, tick, type Snippet } from 'svelte';
	import { loadServerMarkdown, type MarkdownParts } from '../configuratr/markdown.ts';
	import { answeredWords } from './inbox.ts';
	import { text } from './cards.ts';
	import { measure, workOf } from './transcript.ts';
	import type { Thread as Controller } from './thread.ts';
	import QuestionCard from './QuestionCard.svelte';
	import Composer from './Composer.svelte';
	import Copy from './Copy.svelte';
	import type { ChatRow } from '../client/chat.ts';
	import './thread.css';

	let { thread, revision, row, group, navigation, screen, answers }: {
		thread: Controller; revision: number; row: ChatRow; group: string;
		navigation: Snippet; screen?: () => void; answers: Snippet<[unknown]>;
	} = $props();

	let area: HTMLDivElement;
	let content: HTMLDivElement;
	let follow = true;
	let markdown = $state.raw<MarkdownParts | null>(null);
	const view = $derived.by(() => {
		revision;
		const { shown, status, draft, busy, waiting, writable, reason, problem, notice, ended, rtt, requests, cards, unsent } = thread;
		return {
			shown, draft, writable, reason, problem, notice, ended, rtt, cards, unsent,
			busy: busy || waiting, status: waiting ? 'Waiting for a reply from the previous pane.' : status,
			state: shown?.state, kind: shown?.kind,
			requests: requests.map((line) => ({ line, allowed: thread.canDecide(line), refusal: thread.refusal(line) })),
			turns: [...(shown?.turns.values() ?? [])].map((turn) => ({
				...turn, ...workOf(turn), replies: [...turn.items.values()].filter(({ line }) =>
					line.type === 'message' || line.type === 'question.answered')
			}))
		};
	});
	const snapshot = $derived(view.shown);
	const render = (value: string) => {
		try { return markdown?.render(markdown.marked, value) ?? null; }
		catch { return null; }
	};
	const clock = (at: unknown) => {
		const ms = measure(at);
		if (ms == null || !Number.isFinite(new Date(ms).getTime())) return '';
		return new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
	};
	const seconds = (ms: number) => Number((ms / 1000).toFixed(3)) + 's';
	onMount(() => {
		void loadServerMarkdown().then((parts) => markdown = parts, () => {});
		const resize = new ResizeObserver(() => {
			if (follow) area.scrollTop = area.scrollHeight;
		});
		resize.observe(content);
		return () => resize.disconnect();
	});
	$effect(() => {
		if (snapshot) {
			follow = true;
			void tick().then(() => { if (area) area.scrollTop = area.scrollHeight; });
		}
	});
</script>

{#snippet screenButton()}
	{#if screen}
		<button class="bevel" onclick={screen}><svg class="i" aria-hidden="true"><use href="#term" /></svg>Screen</button>
	{/if}
{/snippet}

<header class="conversation-head">
	{@render navigation()}
	<div class="identity">
		<a class="thread-title" href={row.nameHref} target="_blank" rel="noopener" title="Open classic thread in another tab">{row.name}</a>
		<span class="crumb">{row.machine ? row.address : group + ' / ' + row.address}</span>
		{#if view.state}<span class="state-tag" data-state={view.state}>{view.state === 'blocked' ? 'Waiting' : view.state}</span>{/if}
	</div>
	<span class="connection" class:online={!!view.shown}>
		{view.problem ? 'Disconnected' : !view.shown ? 'Connecting' : view.rtt == null ? 'Live' : 'Live ' + Number(view.rtt.toFixed(2)) + ' ms'}
	</span>
	{@render screenButton()}
</header>
<div class="stream" bind:this={area} onscroll={() => follow = area.scrollTop + area.clientHeight >= area.scrollHeight - 48}>
	<div class="transcript" bind:this={content}>
		{#if view.notice && !view.problem}<p class="inbox-notice" role="status">{view.notice}</p>{/if}
		{#if view.problem}
			<div class="inbox-notice" role="alert">
				{view.problem}
				{#if view.ended}<a href="/chat" data-sveltekit-reload>Load Commandr again</a>
				{:else}<button class="bevel" onclick={() => thread.connect()}>Retry</button>{/if}
			</div>
		{:else if view.shown}
			{@const total = measure(view.shown.snapshot.turns_total)}
			{@const sent = measure(view.shown.snapshot.turns_sent)}
			{#if total != null && sent != null && total > sent}<small>Earlier turns not shown: {total - sent}</small>{/if}
			{#each view.turns as turn (turn.id)}
				{#if turn.user}
					<div class="owner">
						{#if turn.user.from === 'hc' && text(turn.user.hc_from)}<span>From hc · {text(turn.user.hc_from)}</span>{/if}
						<div class="bubble">{text(turn.user.text)}</div>
					</div>
				{/if}
				{#if turn.notice}<p>{turn.notice}</p>{/if}
				{#if turn.steps.length}
					<details class="work">
						<summary class="bevel">
							<svg class="i" aria-hidden="true"><use href="#chev" /></svg>
							Worked · {turn.steps.length} {turn.steps.length === 1 ? 'step' : 'steps'}{turn.duration == null ? '' : ' · ' + seconds(turn.duration) + ' tools'}
						</summary>
						<div class="steps">
							{#each turn.steps as { id, line, end } (id)}
								{@const thought = line.type === 'thinking'}
								{@const duration = measure(end?.duration_ms)}
								{@const lines = measure(end?.total_lines)}
								<div class="step">
									<svg class="i" aria-hidden="true"><use href={thought ? '#think' : line.tool === 'Read' ? '#file' : '#term'} /></svg>
									<b>{thought ? 'Thought' : text(line.tool) || 'Tool'}</b>
									<span>{thought ? text(line.text) : text(line.arg) || text(line.header)}</span>
									<small>{[text(end?.status), lines == null ? '' : lines + ' lines', duration == null ? '' : seconds(duration)].filter(Boolean).join(' · ')}</small>
								</div>
							{/each}
						</div>
					</details>
				{/if}
				{#each turn.replies as { id, line } (id)}
					{#if line.type === 'question.answered'}
						<div class="q-answered-inline">{answeredWords(line)}</div>
					{:else}
						{@const source = text(line.text)}
						{@const html = render(source)}
						<div class="prose">
							{#if html === null}<div class="plain">{source}</div>{:else}
								<!-- Only chat-markdown.js output. Session HTML never goes directly to the DOM. -->
								{@html html}
							{/if}
						</div>
						<div class="reply-actions">
							<Copy value={source} label="Copy Markdown" />{@render screenButton()}<time>{clock(line.at)}</time>
						</div>
					{/if}
				{/each}
			{/each}
			{#each view.cards as card (card)}
				<QuestionCard {card} />
			{/each}
			{#each view.requests as { line, allowed, refusal } (JSON.stringify([line.session, line.id, line.kind, line.tool, line.arg,
				line.arg_truncated, line.method, line.respond, line.expires_at]))}
				<section class="request">
					{#if line.kind === 'auth'}
						<header>Login</header>
						<p>Complete the login in the terminal.</p>
					{:else}
						<header><b>Permission</b> {text(line.tool)} <span>{text(line.method)}</span></header>
						{#if text(line.arg)}<pre>{text(line.arg)}</pre>{/if}
						{#if allowed}
							<div class="decisions">
								<button class="bevel primary" disabled={view.busy} onclick={() => thread.decide(line, 'accept')}>Allow</button>
								<button class="bevel danger" disabled={view.busy} onclick={() => thread.decide(line, 'decline')}>Deny</button>
								{#if refusal}<p class="q-status" role="status" data-tone="bad">Not sent: {refusal}</p>{/if}
							</div>
						{:else}
							<p>{line.arg_truncated ? 'Argument cut short. ' : ''}Check the request in the terminal.</p>
						{/if}
					{/if}
				</section>
			{/each}
			{@render answers(view.shown.snapshot.session)}
			{#if view.state === 'blocked' && !view.cards.length && !view.requests.length}
				<p class="inbox-notice">This pane is waiting. Check the terminal.</p>
			{/if}
		{/if}
		{#each view.unsent as { label, words, forget }}
			<p class="q-status" role="status" data-tone="warn">
				{label}: {words} <button class="bevel" type="button" onclick={forget}>Dismiss</button>
			</p>
		{/each}
	</div>
</div>
{#if view.shown}
	<Composer {thread} snapshot={view.shown.snapshot} writable={view.writable} reason={view.reason}
		working={view.state === 'working'} draft={view.draft} busy={view.busy} status={view.status} />
{:else if view.status}
	<p class="inbox-notice" role="status">{view.status}</p>
{/if}
