<script lang="ts">
	import type { TabsState } from './chrome.ts';

	let { tabs, onSelect }: { tabs: TabsState; onSelect: (index: number) => void } = $props();
</script>

<div class="cmp-tabs" id="tabs" role="tablist" aria-label="Options" hidden={!tabs.visible}>
	{#each tabs.items as item, at (item.optionId)}
		<button
			type="button"
			role="tab"
			aria-selected={item.selected}
			data-tab={item.optionId}
			data-picked={String(item.picked)}
			onclick={() => onSelect(at)}
		>{item.label}</button>
	{/each}
</div>
