<script lang="ts">
	import ArtifactrIndex from '../../lib/artifactr/ArtifactrIndex.svelte';
	import LoadError from '../../lib/artifactr/LoadError.svelte';
	import '../../lib/artifactr/artifactr.css';

	let { data } = $props();
</script>

{#if data.first.ok}
	<ArtifactrIndex first={data.first.value} />
{:else}
	<LoadError error={data.first.error} />
{/if}
