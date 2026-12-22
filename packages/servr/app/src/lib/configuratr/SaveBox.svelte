<script lang="ts">
	// The review of one draft: the diff of the preview, then Cancel or Save now. After a refusal it shows the cause and
	// keeps the draft; Reload reads the page data again and makes a new preview of the same draft.
	import type { Editing } from './types.ts';

	let { id, editing }: { id: string; editing: Editing } = $props();

	const draft = $derived(editing.cells[id]?.draft);
	const unknown = $derived(editing.cells[id]?.unknown);
	const phase = $derived(draft?.phase ?? 'idle');
	const reload = $derived(!!unknown || phase === 'refused');
</script>

<div class="cfm-save" class:cfm-refused={phase === 'refused'}>
	{#if draft?.view?.lines.length}
		<pre class="cfm-diff">{#each draft.view.lines as [sign, line], index (index)}<span class={sign === '+' ? 'cfm-plus' : 'cfm-minus'}
					>{`${sign} ${line}\n`}</span
				>{/each}</pre>
	{/if}
	<p class="cfm-small" role="status">
		{#if unknown}
			<strong class="cfm-error">{unknown.note}</strong>
		{:else if phase === 'idle' && editing.busy(id)}
			Wait for the inventory to reload before editing this cell.
		{:else if phase === 'idle'}
			No change yet.
		{:else if phase === 'checking'}
			Reading the change...
		{:else if phase === 'saving'}
			Saving...
		{:else if phase === 'refused'}
			<strong class="cfm-error">Refused: {draft?.view?.note}</strong> Your value stays here.
		{:else}
			{draft?.view?.note}
		{/if}
	</p>
	<div class="cfm-actions">
		{#if draft || editing.openId === id}
			<button type="button" class="cfm-btn" disabled={phase === 'saving'} onclick={() => editing.cancel(id)}>{unknown && !draft ? 'Close' : 'Cancel'}</button>
		{/if}
		<!-- One button that is never `disabled`: it keeps the focus while the save runs and after a refusal. -->
		<button
			type="button"
			class="cfm-btn cfm-main"
			aria-disabled={!reload && phase !== 'ready'}
			onclick={() => (reload ? editing.recheck() : editing.save(id))}>{reload ? 'Reload' : 'Save now'}</button
		>
	</div>
</div>
