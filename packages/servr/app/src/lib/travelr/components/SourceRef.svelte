<script lang="ts">
	import type { TravelrSource } from '../../client/travelr.ts';
	import { isExternalHref, safeHref } from '../format.ts';

	let { source }: { source: TravelrSource | null } = $props();
	const href = $derived(source ? safeHref(source.href) : null);
	const title = $derived(source ? `Source (${source.kind}): ${source.label}` : '');
</script>

{#if source}
	{#if href}
		<a
			class="src-link"
			{href}
			target={isExternalHref(href) ? '_blank' : undefined}
			rel={isExternalHref(href) ? 'noopener noreferrer' : undefined}
			{title}
		>
			{source.label}
		</a>
	{:else}
		<span class="src-plain" {title}>{source.label}</span>
	{/if}
{/if}
