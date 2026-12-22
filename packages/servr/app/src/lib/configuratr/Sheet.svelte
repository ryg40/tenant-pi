<script lang="ts">
	// The detail sheet of one row on the right side: the control of each harness with its diff, a structured editor for a
	// list or a nested value, the raw JSON (read-only) and the explanation. On a wide page it is docked beside the matrix;
	// on a narrow one (`modal`) it slides over the page and holds the focus.
	import type { ConfiguratrInventory } from '../client/configuratr.ts';
	import Control from './Control.svelte';
	import { cellBusy, isChanged, openDraft } from './drafts.ts';
	import Explanation from './Explanation.svelte';
	import { cellsOf, entriesOf, isReadOnly, levelCell, matchesCell, type Cell, type Row } from './matrix.ts';
	import SaveBox from './SaveBox.svelte';
	import type { Editing, ExplanationState, Tab } from './types.ts';

	let {
		row,
		tab,
		modal,
		readBack,
		harnesses,
		labels,
		editing,
		explanations,
		explained,
		onTab,
		onClose
	}: {
		row: Row;
		tab: Tab;
		modal: boolean;
		readBack: string;
		harnesses: ConfiguratrInventory['harnesses'];
		labels: ConfiguratrInventory['harnessLabels'];
		editing: Editing;
		explanations: ConfiguratrInventory['explanations'];
		explained: Readonly<Record<string, ExplanationState>>;
		onTab: (tab: Tab) => void;
		onClose: () => void;
	} = $props();

	const TABS: readonly (readonly [Tab, string])[] = [
		['values', 'Structured'],
		['raw', 'Raw JSON (read-only)'],
		['guide', 'Guide']
	];
	const KINDS = { settings: 'Setting', skills: 'Skill', models: 'Herdr model', modules: 'Module' } as const;

	// The harnesses of the edition with no cell in this row.
	const missing = $derived(row.shared ? [] : Object.entries(row.cells).filter(([, cell]) => !cell).map(([harness]) => labels[harness] ?? harness));
	const saved = $derived(cellsOf(row).find((cell) => matchesCell(cell, editing.saved?.id)));
	// The failed saves of this row that wait for a read.
	const stuck = $derived(
		Object.values(editing.records).filter((record) => record.failure && cellBusy(record) && cellsOf(row).some((cell) => cell.id === record.at))
	);
	const known = (id: string) => explanations.some((item) => item.id === id);
	const guides = $derived(explanations.filter((item) => row.explain.includes(item.id)));

	// A new level can still need a read after Cancel removed its draft.
	const levels = (cell: Cell): Cell[] => {
		const names = entriesOf(cell.value).map(([name]) => name);
		const added = Object.values(editing.records)
			.filter(({ id, at, draft, pending }) => at === cell.id && id !== at && (draft || pending))
			.map(({ id }) => id.slice(cell.id.length + 1));
		return [...new Set([...names, ...added])].map((name) => levelCell(cell, name));
	};
	let model = $state('');
	let level = $state('');

	// The text of one item of a read-only list or object: a package is a text or an object with a `source`.
	const itemText = (item: unknown): string => {
		if (typeof item === 'string') return item;
		const source = Object.fromEntries(entriesOf(item)).source;
		return typeof source === 'string' ? `${source} (with a filter)` : 'an object, see Raw JSON';
	};

	let node: HTMLDialogElement | undefined = $state();
	$effect(() => {
		if (!node) return;
		if (modal && !node.matches(':modal')) {
			const sheet = node;
			const open = () => {
				sheet.close();
				sheet.showModal();
			};
			// While a session check hides the page, a new modal dialog goes above its notice and makes it inert.
			// The sheet turns modal when the page shows again (session-guard.ts).
			if (!document.documentElement.hidden) return open();
			const shown = new MutationObserver(() => {
				if (document.documentElement.hidden) return;
				shown.disconnect();
				open();
			});
			shown.observe(document.documentElement, { attributeFilter: ['hidden'] });
			return () => shown.disconnect();
		} else if (!modal) {
			if (node.matches(':modal')) node.close();
			node.setAttribute('open', '');
		}
	});
</script>

{#snippet box(cell: Cell)}
	{@const record = editing.records[cell.id]}
	{#if record?.failure?.kind === 'unknown' || ((record?.draft || cellBusy(record)) && editing.openId !== cell.id)}<SaveBox id={cell.id} {editing} />{/if}
{/snippet}

{#snippet control(cell: Cell)}
	{@const draft = editing.records[cell.id]?.draft ?? openDraft(cell)}
	{#if draft}
		<Control
			control={draft.control}
			value={draft.value}
			label={cell.name}
			{harnesses}
			removable={draft.start !== null}
			disabled={cellBusy(editing.records[cell.id])}
			onchange={(next) => editing.change(cell, next)}
		/>
	{/if}
{/snippet}

{#snippet locked(cell: Cell)}
	{#if Array.isArray(cell.value)}
		<ul class="cfm-chips">
			{#each cell.value as item, index (index)}<li><span>{itemText(item)}</span></li>{:else}<li class="cfm-small">No item</li>{/each}
		</ul>
	{:else if entriesOf(cell.value).length && row.section !== 'models'}
		<ul class="cfm-chips">
			{#each entriesOf(cell.value) as [name, item] (name)}
				<li><span>{name}{typeof item === 'boolean' ? (item ? ': on' : ': off') : typeof item === 'string' ? `: ${item}` : ''}</span></li>
			{/each}
		</ul>
	{/if}
{/snippet}

<dialog
	class="cfm-sheet"
	aria-labelledby="cfm-sheet-title"
	bind:this={node}
	oncancel={(event) => {
		event.preventDefault();
		onClose();
	}}
>
	<header>
		<div>
			<p class="cfm-kicker">{KINDS[row.section]} · {isReadOnly(row) ? 'read-only' : 'editable'}</p>
			<h2 id="cfm-sheet-title">{row.label}</h2>
			{#if row.path}<p class="cfm-small">{row.path}</p>{/if}
		</div>
		<button type="button" class="cfm-btn" onclick={onClose}>✕ Close</button>
	</header>
	{#if row.description}<p class="cfm-about">{row.description}</p>{/if}
	<div class="cfm-tabs" role="group" aria-label="Views of {row.label}">
		{#each TABS as [id, label] (id)}
			<button type="button" aria-pressed={tab === id} onclick={() => onTab(id)}>{label}</button>
		{/each}
	</div>
	{#if modal && editing.readError}
		<!-- The same alert of the page is behind the modal sheet. -->
		<p class="cfm-alert" role="alert">
			{editing.readError}
			<button type="button" class="cfm-btn" disabled={editing.reading} onclick={editing.recheck}>Reload</button>
		</p>
	{/if}
	{#if modal && readBack}<p role="status">{readBack}</p>{/if}
	{#if saved}<p class="cfm-saved" role="status">✓ {saved.who}: {editing.saved?.note}</p>{/if}

	{#if tab !== 'values'}
		{#each stuck as item (item.id)}
			<strong>{item.name}</strong>
			<SaveBox id={item.id} {editing} />
		{/each}
	{/if}
	{#if tab === 'values'}
		<ul class="cfm-harnesses">
			{#each cellsOf(row) as cell (cell.id)}
				{@const access = cell.access}
				{@const kind = access.kind === 'edit' ? access.control.kind : 'lock'}
				{@const block = kind === 'tools' || kind === 'list' || kind === 'levels' || kind === 'role'}
				<li>
					<div class="cfm-line">
						<div>
							<strong>{cell.who}</strong>
							{#if cell.where}<span class="cfm-small">{cell.where}</span>{/if}
						</div>
						{#if kind === 'lock' || block}
							<span class="cfm-value cfm-{cell.look}" class:cfm-locked={kind === 'lock'}>{cell.text} {cell.unit}</span>
						{:else}
							<div class="cfm-control">{@render control(cell)}</div>
						{/if}
					</div>
					{#if editing.records[cell.id]?.failure?.kind === 'partial'}<p class="cfm-small cfm-error" role="status">{editing.records[cell.id].failure?.note}</p>{/if}
					{#if access.kind === 'lock'}
						{@render locked(cell)}
						{#each stuck.filter((item) => item.at === cell.id) as item (item.id)}
							<SaveBox id={item.id} {editing} />
						{/each}
						<p class="cfm-small">Locked: {access.reason}</p>
					{:else if access.control.kind === 'levels'}
						{@const options = access.control.options}
						{@const replacing = `${cell.id}#${model.trim()}`}
						<ul class="cfm-entries">
							{#each levels(cell) as entry (entry.id)}
								{@const name = entry.id.slice(cell.id.length + 1)}
								<li class:cfm-differs={isChanged(editing.records[entry.id]?.draft)}>
									<div class="cfm-line">
										<code>{name}</code>
										<div class="cfm-control">
											{@render control(entry)}
											<button type="button" class="cfm-remove" aria-label="Remove {name}" disabled={cellBusy(editing.records[entry.id])} onclick={() => editing.change(entry, null)}>✕</button>
										</div>
									</div>
									{@render box(entry)}
								</li>
							{/each}
						</ul>
						<form
							class="cfm-add"
							onsubmit={(event) => {
								event.preventDefault();
								editing.change(levelCell(cell, model.trim()), level);
								model = '';
							}}
						>
							<input type="text" maxlength="200" autocomplete="off" spellcheck="false" aria-label="Model name of a new entry" placeholder="provider/modelId" title="Use provider/modelId." bind:value={model} />
							<select aria-label="Thinking level of a new entry" bind:value={level}>
								<option value="" disabled>level</option>
								{#each options as option (option)}<option value={option}>{option}</option>{/each}
							</select>
							<button type="submit" class="cfm-btn" disabled={!/^[^/]+\/.+$/.test(model.trim()) || !level || cellBusy(editing.records[replacing])}>Add</button>
						</form>
					{:else if block}
						{@render control(cell)}
						{@render box(cell)}
					{:else}
						{@render box(cell)}
					{/if}
				</li>
			{/each}
			{#if missing.length}<li class="cfm-small">{missing.join(', ')}: n/a, the harness does not have this function.</li>{/if}
		</ul>
		{#if row.facts.length}
			<dl class="cfm-facts">
				{#each row.facts as [name, value] (name)}<dt>{name}</dt><dd>{value}</dd>{/each}
			</dl>
		{/if}
	{:else if tab === 'raw'}
		<pre class="cfm-raw">{JSON.stringify(row.raw, null, 2)}</pre>
	{:else}
		{#each guides as item (item.id)}
			<Explanation {item} state={explained[item.id]} {known} />
		{:else}
			<p class="cfm-small">No explanation for this row.</p>
		{/each}
	{/if}
</dialog>
