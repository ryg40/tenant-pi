<script lang="ts">
	// A value of a settings file (value_html of configuratr_page.py): an object or a list as indented JSON, a missing
	// value as "not set", each other value as JSON in a code chip.
	let { value }: { value: unknown } = $props();
</script>

{#if value !== null && typeof value === 'object'}
	<pre class="cfg-value">{JSON.stringify(value, null, 2)}</pre>
{:else if value === null || value === undefined}
	<span class="cfg-none">not set</span>
{:else}
	<code>{JSON.stringify(value)}</code>
{/if}
