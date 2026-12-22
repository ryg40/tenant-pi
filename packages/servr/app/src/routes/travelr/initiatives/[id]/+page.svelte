<script lang="ts">
	import { privateTitle } from '../../../../lib/client/session-guard.ts';
	import { plural, stateMeta } from '../../../../lib/travelr/format.ts';
	import InitiativeTree from '../../../../lib/travelr/components/InitiativeTree.svelte';
	import '../../../../lib/travelr/travelr.css';

	let { data } = $props();
</script>

<svelte:head>
	<title>{privateTitle(`${data.tree.ok ? data.tree.value.initiative.name : data.id} - Travelr - servr`)}</title>
</svelte:head>

<a class="back-link" href="/travelr">&larr; Back to Travelr overview</a>

{#if !data.tree.ok}
	<section class="surface-panel">
		<h1>{data.id}</h1>
		<p class="error-state" role="alert">{data.tree.error.message}</p>
	</section>
{:else}
	{@const init = data.tree.value.initiative}
	{@const badge = stateMeta(init.stateWord)}
	<section class="surface-panel">
		<div class="panel-head">
			<h1>{init.name}</h1>
			{#if badge}
				<span class="init-status-badge {badge.slug}">{badge.label}</span>
			{/if}
			<span class="panel-meta">
				{plural(init.total, 'branch', 'branches')} · {plural(init.issueTotal, 'issue')}
			</span>
		</div>
		{#if init.goal}
			<p class="init-summary">{init.goal}</p>
		{/if}
		<InitiativeTree tree={data.tree.value} />
	</section>
{/if}
