<script lang="ts">
	// One explanation in the sheet (explanations_html of configuratr_page.py): the catalog text and the part of the module
	// guide. The guide renders with the Markdown renderer of the Chatr pages, or shows as text when it did not load.
	import { retarget } from './markdown.ts';
	import type { ExplanationState } from './types.ts';

	let {
		item,
		state,
		known
	}: {
		item: { id: string; name: string; title: string };
		state: ExplanationState | undefined;
		// True for the id of an explanation of the page.
		known: (id: string) => boolean;
	} = $props();

	const FACTS = [
		['when_on', 'When on'],
		['when_off', 'When off'],
		['needs', 'Needs']
	] as const;

	// A guide link to a heading of the guide (#name) goes to the explanation x-name of the page.
	const links = (node: HTMLElement) => retarget(node, known);
</script>

<section class="cfm-explain">
	<h3>{item.title} <code>{item.name}</code></h3>
	{#if !state || state.kind === 'loading'}
		<p class="cfm-small" role="status">Loading the explanation...</p>
	{:else if state.kind === 'error'}
		<p class="cfm-alert" role="status">{state.message}</p>
	{:else}
		{@const value = state.value}
		{@const facts = FACTS.filter(([key]) => value[key])}
		<p>{value.description}</p>
		{#if facts.length}
			<dl>
				{#each facts as [key, label] (key)}
					<dt>{label}</dt>
					<dd>{value[key]}</dd>
				{/each}
			</dl>
		{/if}
		{#if value.docs}<p class="cfm-small">Document: <code>{value.docs}</code></p>{/if}
		{#if !value.guide}
			<p class="cfm-small">The module guide has no section for this item.</p>
		{:else if state.html !== null}
			<!-- The renderer escapes raw HTML and keeps only http, https, mailto and in-page links. -->
			<article class="markdown" use:links>{@html state.html}</article>
		{:else}
			<pre class="cfm-raw">{value.guide}</pre>
		{/if}
	{/if}
</section>
