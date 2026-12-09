<script lang="ts">
	import { page } from '$app/state';
</script>

<svelte:head>
	<title>{page.status} - servr</title>
</svelte:head>

<section class="error-card">
	<h1>{page.status}</h1>
	<p class="fail">{page.error?.message || 'Page not found.'}</p>
	<p><a href="/travelr">Back to Travelr</a></p>
</section>
