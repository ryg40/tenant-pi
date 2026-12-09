<script lang="ts">
	import ArtifactrArchive from '../../../lib/artifactr/ArtifactrArchive.svelte';
	import LoadError from '../../../lib/artifactr/LoadError.svelte';
	import '../../../lib/artifactr/artifactr.css';

	let { data } = $props();
</script>

{#if data.first.ok}
	<ArtifactrArchive first={data.first.value} />
{:else}
	<LoadError error={data.first.error} />
{/if}
