<script lang="ts">
	import type { TravelrInitiative, TravelrSession } from '../../client/travelr.ts';
	import { formatDateShort, formatExact } from '../format.ts';
	import SourceRef from './SourceRef.svelte';

	let { session, previous, initiative, inspect, virtualIndex, measure }: {
		session: TravelrSession;
		previous?: TravelrSession;
		initiative: TravelrInitiative | null;
		inspect: (id: string) => void;
		virtualIndex?: number;
		measure?: (node: HTMLLIElement | null) => void;
	} = $props();
	const failed = $derived(session.state === 'update failed');
	const day = $derived(formatDateShort(session.endedAt));

	function bindRow(node: HTMLLIElement, _index: number | undefined) {
		if (!measure) return;
		measure(node);
		return {
			update() {
				measure(node);
			},
			destroy() {
				measure(null);
			}
		};
	}
</script>

<li class="session-row" data-index={virtualIndex} use:bindRow={virtualIndex}>
	{#if !previous || formatDateShort(previous.endedAt) !== day}
		<h3 class="chronicle-day">{day || 'Unknown date'}</h3>
	{/if}
	<div class="chronicle-entry" class:is-failed={failed}>
		<div class="chronicle-head">
			{#if session.repo}
				<a class="repo-pill" href="/travelr/repos/{encodeURIComponent(session.repo)}">{session.repo}</a>
			{/if}
			{#if initiative}
				<button type="button" class="session-focus" onclick={() => inspect(initiative.id)}>
					{initiative.name}
				</button>
			{/if}
			{#if failed}<span class="session-state-failed">Update failed</span>{/if}
			<span class="session-host">{session.host}</span>
			{#if day && session.endedAt !== day}
				<time datetime={session.endedAt} title={formatExact(session.endedAt)}>
					{formatExact(session.endedAt).slice(11, 16)}
				</time>
			{/if}
		</div>
		{#if !failed}{session.outcome || 'No outcome recorded.'}{/if}
		<SourceRef source={session.source} />
	</div>
</li>
