<script lang="ts">
	import type { SessionHeadState } from './chrome.ts';

	let { head }: { head: SessionHeadState } = $props();
</script>

<header class="cmp-session-head" id="sessionHead">
	<span
		class="cmp-type"
		id="type"
		hidden={!head.typeVisible}
		data-type={head.typeKind}
		data-workflow={head.typeWorkflow ?? undefined}
	>{head.typeText}</span>
	<span class="cmp-origin" id="origin" hidden={!head.originItems.length}>
		{#each head.originItems as item (item)}
			<span class="cmp-origin-item" title={item}>{item}</span>
		{/each}
	</span>
	<h1 id="title">{head.title}</h1>
	<span class="cmp-state" id="state" role="status" aria-live="polite" data-status={head.stateStatus}>{head.stateText}</span>
</header>
