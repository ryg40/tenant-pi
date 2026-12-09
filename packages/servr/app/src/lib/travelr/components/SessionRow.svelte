<script lang="ts">
	import type { TravelrSession } from '../../client/travelr.ts';
	import { formatAge, formatExact } from '../format.ts';
	import SourceRef from './SourceRef.svelte';

	let {
		session,
		virtualIndex,
		virtualStart,
		measure
	}: {
		session: TravelrSession;
		virtualIndex?: number;
		virtualStart?: number;
		measure?: (node: HTMLLIElement | null) => void;
	} = $props();
	const failed = $derived(session.state === 'update failed');
	const outcome = $derived(session.outcome || (failed ? 'Session update failed.' : 'No outcome recorded.'));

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

<li
	class="session-row"
	class:is-failed={failed}
	class:virtual-row={virtualStart !== undefined}
	data-index={virtualIndex}
	style:transform={virtualStart !== undefined ? `translateY(${virtualStart}px)` : undefined}
	use:bindRow={virtualIndex}
>
	<time class="session-time" datetime={session.endedAt} title={formatExact(session.endedAt)}>
		{formatAge(session.endedAt)}
	</time>
	{#if session.repo}
		<a class="repo-pill" href="/travelr/repos/{encodeURIComponent(session.repo)}" title="Open {session.repo}">
			{session.repo}
		</a>
	{:else}
		<span class="repo-pill">unknown</span>
	{/if}
	<span class="session-host">{session.host}</span>
	<span class="session-outcome">
		{outcome}
		<SourceRef source={session.source} />
	</span>
	{#if failed}
		<span class="session-state-failed">update failed</span>
	{/if}
</li>
