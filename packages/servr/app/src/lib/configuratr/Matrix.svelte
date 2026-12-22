<script lang="ts">
	// The matrix: one row for each function, one cell for each harness of the edition, and the state of the row. A click on a cell opens
	// its popover: the control with the diff and Save now, or the reason of its lock. A list, a nested value and the row
	// name open the detail sheet instead. An unknown result keeps Reload next to its cell.
	import { tick } from 'svelte';
	import Control from './Control.svelte';
	import { cellBusy, draftValue, isChanged, openDraft, type CellRecord } from './drafts.ts';
	import type { ConfiguratrHarness } from '../client/configuratr.ts';
	import { cellsOf, isReadOnly, matchesCell, type Cell, type Group, type Harness, type Row } from './matrix.ts';
	import SaveBox from './SaveBox.svelte';
	import type { Editing } from './types.ts';

	let {
		groups,
		harnesses,
		labels,
		selected,
		editing,
		onOpen,
		onClose,
		onSelect
	}: {
		groups: readonly Group[];
		// The columns: the harnesses of the edition, in their order.
		harnesses: readonly ConfiguratrHarness[];
		labels: Record<Harness, string>;
		selected: string | null;
		editing: Editing;
		onOpen: (row: Row, cell: Cell) => void;
		onClose: () => void;
		onSelect: (row: Row) => void;
	} = $props();

	const inSheet = (cell: Cell) =>
		cell.access.kind === 'edit' && (cell.access.control.kind === 'list' || cell.access.control.kind === 'levels');
	const full = (cell: Cell) => (typeof cell.value === 'string' ? cell.value : `${cell.text} ${cell.unit}`.trim());

	// The records of a cell: its own, and the ones of its entries (modelThinkingLevels).
	const some = (cell: Cell, test: (record: CellRecord) => boolean) =>
		Object.values(editing.records).some((record) => record.at === cell.id && test(record));
	const hasDraft = (cell: Cell) => some(cell, ({ draft }) => isChanged(draft));
	const isUnknown = (cell: Cell) => some(cell, ({ failure }) => failure?.kind === 'unknown');
	const failureOf = (cell: Cell) =>
		Object.values(editing.records).find(({ at, failure }) => at === cell.id && failure && failure.kind !== 'unknown')?.failure?.note;
	const isSaved = (cell: Cell) => matchesCell(cell, editing.saved?.id);

	// Two skills of different packages can have one name: their rows show the folder too.
	const folder = (path: string) => path.split('/').slice(-3, -1).join('/');
	const twins = $derived.by(() => {
		const labels = groups.flatMap((group) => group.rows).filter((row) => row.section === 'skills').map((row) => row.label);
		return new Set(labels.filter((label, at) => labels.indexOf(label) !== at));
	});

	function stateOf(row: Row): { sign: string; words: string; tone: string } {
		const cells = cellsOf(row);
		if (cells.some(isUnknown)) return { sign: '?', words: 'Save result unknown', tone: 'cfm-error' };
		const failure = cells.map(failureOf).find(Boolean);
		if (failure) return { sign: '!', words: failure, tone: 'cfm-error' };
		if (cells.some(hasDraft)) return { sign: '◆', words: 'A draft is open', tone: 'cfm-warn' };
		if (cells.some(isSaved)) return { sign: '✓', words: 'Saved', tone: 'cfm-ok' };
		if (row.differs) return { sign: '≠', words: 'The harnesses differ', tone: 'cfm-warn' };
		if (isReadOnly(row)) return { sign: 'RO', words: 'Read-only', tone: '' };
		return { sign: 'ok', words: 'Editable, no difference', tone: 'cfm-ok' };
	}

	function clicked(row: Row, cell: Cell) {
		if (inSheet(cell) || some(cell, ({ id, failure }) => id !== cell.id && !!failure)) onSelect(row);
		else if (editing.openId === cell.id) onClose();
		else onOpen(row, cell);
	}

	// The open popover takes the focus and comes into view; at its end the focus goes back to the cell.
	function popover(node: HTMLElement) {
		const button = node.parentElement?.querySelector<HTMLElement>('.cfm-cell');
		void tick().then(() => {
			node.querySelector<HTMLElement>('select:enabled, input:enabled, button:enabled')?.focus({ preventScroll: true });
			node.scrollIntoView({ block: 'nearest' });
		});
		return {
			destroy() {
				if (node.contains(document.activeElement) || document.activeElement === document.body) button?.focus();
			}
		};
	}
</script>

{#snippet chip(row: Row, cell: Cell)}
	{@const draft = hasDraft(cell)}
	{@const own = editing.records[cell.id]?.draft}
	{@const unknown = isUnknown(cell)}
	{@const status = unknown ? 'Save result unknown' : full(cell)}
	{@const failure = failureOf(cell)}
	{@const locked = cell.access.kind === 'lock'}
	{@const now = own && isChanged(own) ? draftValue(own) : cell}
	<button
		type="button"
		class="cfm-cell cfm-{unknown ? 'error' : draft ? 'draft' : cell.look}"
		class:cfm-locked={locked}
		class:cfm-just={isSaved(cell) && !draft && !failure && !unknown}
		class:cfm-failed={!!failure || unknown}
		aria-haspopup="dialog"
		aria-expanded={editing.openId === cell.id}
		aria-label="{cell.name}: {status}{locked ? ', read-only' : ''}{draft && !unknown ? ', draft not saved' : ''}{failure ? `. ${failure}` : ''}"
		title="{status}{cell.access.kind === 'lock' ? `. ${cell.access.reason}` : ''}{failure ? `. ${failure}` : ''}"
		onclick={() => clicked(row, cell)}
	>
		{#if draft && !unknown}<span class="cfm-mark" aria-hidden="true">◆</span>{/if}
		{#if locked}
			<svg class="cfm-lock" viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 5V3.5a2.5 2.5 0 0 1 5 0V5M2.5 5h7v5.5h-7z" /></svg>
		{/if}
		<span class="cfm-text">{unknown ? '?' : now.text}</span>{#if !unknown && now.unit}<span class="cfm-unit">{now.unit}</span>{/if}
	</button>
	{#if unknown}
		<button type="button" class="cfm-btn cfm-reload" aria-label="Reload {cell.name}" onclick={editing.recheck}>Reload</button>
	{/if}
	{#if editing.openId === cell.id}
		<div
			class="cfm-pop"
			role="dialog"
			tabindex="-1"
			aria-label={cell.name}
			use:popover
		>
			<p class="cfm-pop-name">{cell.name}</p>
			{#if failure && editing.records[cell.id]?.failure?.kind === 'partial'}<p class="cfm-small cfm-error">{failure}</p>{/if}
			{#if cell.access.kind === 'lock'}
				<p>{status}</p>
				<p class="cfm-small">Locked: {cell.access.reason}</p>
				{#if !unknown}<div class="cfm-actions"><button type="button" class="cfm-btn" onclick={onClose}>Close</button></div>{/if}
			{:else}
				{@const shown = own ?? openDraft(cell)}
				{#if shown}
					<div class="cfm-control">
						<Control
							control={shown.control}
							value={shown.value}
							label={cell.name}
							{harnesses}
							removable={shown.start !== null}
							disabled={cellBusy(editing.records[cell.id])}
							onchange={(next) => editing.change(cell, next)}
						/>
					</div>
				{/if}
			{/if}
			{#if !locked || unknown}<SaveBox id={cell.id} {editing} />{/if}
		</div>
	{/if}
{/snippet}

<table class="cfm-table" class:cfm-one={harnesses.length === 1}>
	<colgroup><col />{#each harnesses as harness (harness.id)}<col class="cfm-col" />{/each}<col class="cfm-col-state" /></colgroup>
	<thead>
		<tr>
			<th scope="col">Function</th>
			{#each harnesses as harness (harness.id)}
				<th scope="col"><span class="cfm-long">{labels[harness.id]}</span><abbr class="cfm-short" title={labels[harness.id]}>{harness.short}</abbr></th>
			{/each}
			<th scope="col">State</th>
		</tr>
	</thead>
	{#each groups as group (group.id)}
		<tbody>
			<tr class="cfm-group" class:cfm-sub={group.sub} id={group.id}>
				<th scope="rowgroup" colspan={harnesses.length + 2}>{group.title}{#if group.note}{' '}<span>· {group.note}</span>{/if}</th>
			</tr>
			{#each group.rows as row (row.id)}
				{@const state = stateOf(row)}
				<tr class="cfm-row" class:cfm-differs={row.differs} class:cfm-selected={selected === row.id}>
					<th scope="row">
						<button type="button" class="cfm-name" id="row:{row.id}" aria-pressed={selected === row.id} title={row.path || row.label} onclick={() => onSelect(row)}
							>{row.label}{#if group.id === 'differences'}<span>{row.section === 'skills' ? 'skill' : 'setting'}</span>{/if}{#if twins.has(row.label)}<span class="cfm-folder">{folder(row.path)}</span>{/if}</button
						>
					</th>
					{#if row.shared}
						<td colspan={harnesses.length}>{@render chip(row, row.shared)}</td>
					{:else}
						{#each harnesses as harness (harness.id)}
							{@const cell = row.cells[harness.id]}
							<td>{#if cell}{@render chip(row, cell)}{:else}<span class="cfm-na">n/a</span>{/if}</td>
						{/each}
					{/if}
					<td class="cfm-state {state.tone}"><span aria-hidden="true" title={state.words}>{state.sign}</span><span class="cfm-sr">{state.words}</span></td>
				</tr>
			{/each}
		</tbody>
	{/each}
</table>
