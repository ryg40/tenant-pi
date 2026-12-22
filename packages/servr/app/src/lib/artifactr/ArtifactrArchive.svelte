<script lang="ts">
	import type { ArtifactrPage } from '../client/artifactr.ts';
	import ArtifactrIndex from './ArtifactrIndex.svelte';

	let { first }: { first: ArtifactrPage } = $props();
</script>

<ArtifactrIndex {first} archived />
