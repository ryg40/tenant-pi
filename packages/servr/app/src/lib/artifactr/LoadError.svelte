<script lang="ts">
	import type { ApiError } from '../client/http.ts';

	let { error }: { error: ApiError } = $props();
</script>

<section class="error-card">
	<h1>Artifactr</h1>
	{#if error.kind === 'login'}
		<p>Log in first. <a href="/login?next={encodeURIComponent('/artifactr')}" data-sveltekit-reload>Log in</a></p>
	{:else}
		<p class="fail">The list did not load: {error.message}</p>
	{/if}
</section>
