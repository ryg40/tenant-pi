<script lang="ts">
	let { value, label, compact = false }: { value: string; label: string; compact?: boolean } = $props();
	let note = $state('');
	async function copy() {
		try {
			await navigator.clipboard.writeText(value);
			note = 'Copied';
		} catch {
			note = 'Copy failed. Select the text to copy it.';
		}
	}
</script>

<button class="bevel" title={label} aria-label={label} onclick={copy}>
	<svg class="i" aria-hidden="true"><use href="#copy" /></svg>{#if !compact}{label}{/if}
</button>
{#if note}<span role="status" class="copy-note">{note}</span>{/if}
