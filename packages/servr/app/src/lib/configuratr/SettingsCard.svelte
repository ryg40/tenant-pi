<script lang="ts">
	// One harness settings file (settings_html of configuratr_page.py). With the edit facts of the local address, a
	// row for each allow-listed key in its order: an edit control for each key of the editable set, "read-only" for
	// the others; a key that the file does not set shows only when it is editable.
	import type { ChangeBody, ConfiguratrControl, ConfiguratrSettingsFile } from '../client/configuratr.ts';
	import EditControl from './EditControl.svelte';
	import Value from './Value.svelte';

	let {
		block,
		edit,
		levels,
		onReview
	}: {
		block: ConfiguratrSettingsFile;
		edit: boolean;
		levels: readonly string[];
		onReview: (body: ChangeBody) => void;
	} = $props();

	type Row = { key: string; explain: string; value: unknown; control: ConfiguratrControl | null };

	const rows = $derived.by((): Row[] => {
		const values = new Map(block.keys.map((row) => [row.key, row]));
		if (!edit || !block.controls) {
			return block.keys.map((row) => ({ key: row.key, explain: row.explain, value: row.value, control: null }));
		}
		const out: Row[] = [];
		for (const control of block.controls) {
			const row = values.get(control.key);
			if (!row && control.kind === 'read-only') continue;
			out.push({ key: control.key, explain: row?.explain ?? control.explain, value: row?.value ?? null, control });
		}
		return out;
	});
	const editing = $derived(edit && block.controls !== undefined);
</script>

<article class="cfg-card">
	<h3>{block.label}</h3>
	<p class="cfg-path"><code>{block.path}</code></p>
	{#if block.state !== 'ok'}
		<p class="cfg-none">The file is {block.state}.</p>
	{:else}
		{#if rows.length}
			<div class="cfg-scroll">
				<table class="cfg-table">
					<thead>
						<tr>
							<th scope="col">Key</th>
							<th scope="col">Value</th>
							{#if editing}<th scope="col">Change</th>{/if}
						</tr>
					</thead>
					<tbody>
						{#each rows as row (row.key)}
							<tr>
								<th scope="row"><a href="#{row.explain}">{row.key}</a></th>
								<td><Value value={row.value} /></td>
								{#if editing}
									<td>
										{#if row.control && row.control.kind !== 'read-only'}
											<EditControl
												harness={block.harness}
												control={row.control}
												value={row.value}
												{levels}
												{onReview}
											/>
										{:else}
											<span class="cfg-none">read-only</span>
										{/if}
									</td>
								{/if}
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{:else}
			<p class="cfg-none">No key of the list is set.</p>
		{/if}
		{#if block.compactModels}
			<p class="cfg-note">
				For a model with its own <code>modelSettings.&lt;model&gt;.autoCompactWindow</code>, that value wins over
				<code>autoCompactWindow</code>. Models with their own value in this file: {block.compactModels}.
			</p>
		{/if}
	{/if}
</article>
