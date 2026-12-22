<script lang="ts">
	import Configuratr from '../../lib/configuratr/Configuratr.svelte';
	import '../../lib/configuratr/configuratr.css';

	let { data } = $props();
</script>

{#if data.first.ok}
	<Configuratr first={data.first.value} />
{:else}
	<main class="cfg">
		<section class="error-card">
			<h1>Configuratr</h1>
			{#if data.first.error.kind === 'login'}
				<p>Log in first. <a href="/login?next={encodeURIComponent('/configuratr')}" data-sveltekit-reload>Log in</a></p>
			{:else}
				<p class="fail">The page did not load: {data.first.error.message}</p>
			{/if}
		</section>
	</main>
{/if}
