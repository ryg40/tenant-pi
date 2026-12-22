<script lang="ts">
	import { getTravelrInitiative, type TravelrInitiative } from '../../client/travelr.ts';
	import { formatAge, formatExact, plural, stageMeta, stateMeta } from '../format.ts';
	import InitiativeTree from './InitiativeTree.svelte';
	import SourceRef from './SourceRef.svelte';
	import StageLegend from './StageLegend.svelte';

	let { initiatives, selected, inspect, staleIssueDays }: {
		initiatives: readonly TravelrInitiative[];
		selected: string | null;
		inspect: (id: string) => void;
		staleIssueDays: number;
	} = $props();

	const lead = $derived(initiatives.find((init) => init.id === selected)
		?? initiatives.find((init) => init.total > 0) ?? initiatives[0]);
	const ordered = $derived(lead ? [lead, ...initiatives.filter((init) => init !== lead)] : []);
	let tree = $derived(lead ? getTravelrInitiative(lead.id) : null);
</script>

<section id="sec-initiatives" class="surface-panel" aria-labelledby="initiatives-heading" tabindex="-1">
	<div class="panel-head">
		<h2 id="initiatives-heading">Initiative &amp; tree inspector</h2>
		<span class="panel-meta">Choose an initiative to see its path tree.</span>
	</div>
	<StageLegend />
	<div class="initiatives-list">
		{#each ordered as init (init.id)}
			{@const badge = stateMeta(init.stateWord)}
			{@const focused = init.id === lead.id}
			<article class="init-block" class:focused data-color={init.color}>
				<div class="init-title-line">
					<h3 class="init-name">
						{#if focused}
							<a href="/travelr/initiatives/{encodeURIComponent(init.id)}">{init.name}</a>
						{:else}
							<button type="button" onclick={() => inspect(init.id)}>{init.name}</button>
						{/if}
					</h3>
					{#if badge}
						<span class="init-status-badge {badge.slug}">
							{badge.label}{#if init.activeTotal}{' · '}{init.landed}/{init.activeTotal} active landed{/if}
						</span>
					{/if}
				</div>
				{#if focused && init.goal}
					<p class="init-summary">{init.goal}</p>
				{/if}
				<div class="init-row">
					<div>
						{#if init.total > 0}
							<svg class="seg-bar" viewBox="0 0 {init.total} 1" preserveAspectRatio="none" aria-hidden="true">
								{#each init.stages as s, i (s.stage)}
									{@const start = init.stages.slice(0, i).reduce((sum, entry) => sum + entry.count, 0)}
									<rect class="seg-{stageMeta(s.stage).slug}" x={start} width={s.count} height="1" />
								{/each}
							</svg>
						{/if}
						<div class="init-stage-counts">
							{#each init.stages as s (s.stage)}
								{#if s.count > 0}
									<span>{s.count} {s.stage}</span>
								{/if}
							{/each}
							<span>{plural(init.issueTotal, 'issue link')}</span>
							{#if init.staleTotal}<span class="stale-badge reason-inactive">{init.staleTotal} stale</span>{/if}
						</div>
					</div>
					{#if init.latest}
						{@const moment = init.latest.updatedAt || init.latest.milestoneDate}
						<div class="move-head">
							{#if moment}
								<time datetime={moment} title={formatExact(moment)}>Moved {formatAge(moment)}</time>
							{/if}
							<SourceRef source={init.latest.milestoneSource} />
						</div>
					{:else}
						<span class="panel-meta">No activity yet</span>
					{/if}
				</div>
				{#if init.latest?.milestone}
					<p class="move-detail"><strong>{init.latest.title}:</strong> {init.latest.milestone}</p>
				{/if}
				{#if focused && tree}
					{#await tree}
						<p class="loading-note">Loading path tree...</p>
					{:then result}
						{#if result.ok}
							<InitiativeTree tree={result.value} {staleIssueDays} />
						{:else}
							<p class="error-state" role="alert">{result.error.message}</p>
							<button type="button" class="action-btn" onclick={() => tree = getTravelrInitiative(init.id)}>Retry tree</button>
						{/if}
					{/await}
				{/if}
			</article>
		{:else}
			<p class="empty-state">No initiatives recorded yet.</p>
		{/each}
	</div>
</section>
