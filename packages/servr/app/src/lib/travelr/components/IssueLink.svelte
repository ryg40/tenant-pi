<script lang="ts">
	import { isExternalHref, safeHref } from '../format.ts';

	let { href, number, repo }: { href: string; number: number; repo?: string } = $props();
	const url = $derived(safeHref(href));
	const label = $derived(`${repo ?? ''}#${number}`);
</script>

{#if url}
	<a
		class="issue-num-link"
		href={url}
		target={isExternalHref(url) ? '_blank' : undefined}
		rel={isExternalHref(url) ? 'noopener noreferrer' : undefined}
	>{label}</a>
{:else}
	<span class="issue-num-plain">{label}</span>
{/if}
