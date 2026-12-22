<script lang="ts">
	import { BAR_ORDER, stageMeta } from '../format.ts';
</script>

<div class="stage-legend" role="group" aria-label="Stage and stale issue keys">
	{#each BAR_ORDER as stage (stage)}
		<span class="stage-key" data-stage={stage}>{stageMeta(stage).label}</span>
	{/each}
	<span class="stale-badge reason-merged">Open, work merged</span>
	<span class="stale-badge reason-drift">Text drift</span>
	<span class="stale-badge reason-inactive">Quiet</span>
</div>
