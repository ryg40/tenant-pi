<script lang="ts">
	// The review of one draft: the diff of the preview, then Cancel or Save now. After a refusal it shows the cause and
	// keeps the draft; Reload reads the page data again and makes a new preview of the same draft.
	import { phaseOf } from './drafts.ts';
	import type { Editing } from './types.ts';

	let { id, editing }: { id: string; editing: Editing } = $props();

	const record = $derived(editing.records[id]);
	const draft = $derived(record?.draft);
	const phase = $derived(phaseOf(record));
	const reload = $derived(phase === 'unknown' || phase === 'refused' || phase === 'waiting');
</script>

<div class="cfm-save" class:cfm-refused={phase === 'refused'}>
	{#if draft?.view?.lines.length}
		<pre class="cfm-diff">{#each draft.view.lines as [sign, line], index (index)}<span class={sign === '+' ? 'cfm-plus' : 'cfm-minus'}
					>{`${sign} ${line}\n`}</span
				>{/each}</pre>
	{/if}
	<p class="cfm-small" role="status">
		{#if phase === 'unknown'}
			<strong class="cfm-error">{record?.failure?.note}</strong>
		{:else if phase === 'waiting'}
			Wait for the inventory to reload before editing this cell.
		{:else if phase === 'idle'}
			No change yet.
		{:else if phase === 'checking'}
			Reading the change...
		{:else if phase === 'saving'}
			Saving...
		{:else if phase === 'refused'}
			<strong class="cfm-error">Refused: {draft?.view?.refused ? draft.view.note : record?.failure?.note}</strong>{#if draft}{' '}Your value stays here.{/if}
		{:else}
			{draft?.view?.note}
		{/if}
	</p>
	<div class="cfm-actions">
		{#if draft || editing.openId === id}
			<button type="button" class="cfm-btn" disabled={phase === 'saving'} onclick={() => editing.cancel(id)}>{draft || phase === 'idle' ? 'Cancel' : 'Close'}</button>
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
