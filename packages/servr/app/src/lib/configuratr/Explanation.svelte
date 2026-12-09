<script lang="ts">
	// One explanation (explanations_html of configuratr_page.py). Its text loads when it opens; the part of the module
	// guide renders with the Markdown renderer of the Chatr pages, or shows as text when the renderer did not load.
	import { retarget } from './markdown.ts';
	import type { ExplanationState } from './types.ts';

	let {
		item,
		open,
		state,
		onToggle
	}: {
		item: { id: string; name: string; title: string };
		open: boolean;
		state: ExplanationState | undefined;
		onToggle: () => void;
	} = $props();

	const FACTS = [
		['when_on', 'When on'],
		['when_off', 'When off'],
		['needs', 'Needs']
	] as const;

	// A guide link to a heading of the guide (#name) goes to the explanation x-name of the page.
	function links(node: HTMLElement) {
		retarget(node, (id) => document.getElementById(id) !== null);
	}
</script>

<section class="cfg-explain" id={item.id}>
	<h3>
		<button type="button" class="cfg-open" aria-expanded={open} onclick={onToggle}
			>{item.title} <code>{item.name}</code></button
		>
	</h3>
	{#if open}
		{#if !state || state.kind === 'loading'}
			<p class="cfg-loading" role="status">Loading the explanation...</p>
		{:else if state.kind === 'error'}
			<p class="cfg-alert" role="status">{state.message}</p>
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
			{#if value.docs}
				<p class="cfg-sub">Document: <code>{value.docs}</code></p>
			{/if}
			{#if value.guide}
				<details class="cfg-guide">
					<summary>From the module guide</summary>
					{#if state.html !== null}
						<!-- The renderer escapes raw HTML and keeps only http, https, mailto and in-page links. -->
						<article class="markdown" use:links>{@html state.html}</article>
					{:else}
						<pre class="md-source">{value.guide}</pre>
					{/if}
				</details>
			{:else}
				<p class="cfg-none">The module guide has no section for this item.</p>
			{/if}
		{/if}
	{/if}
</section>
