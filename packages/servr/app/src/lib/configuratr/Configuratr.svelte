<script lang="ts">
	// The Configuratr app page: the kit of this host as one matrix. One row for each function (a setting, a skill, a Herdr
	// role model, a module), one cell for each harness of the edition (`harnesses` of the answer), the rows that differ first. A cell saves one entry at once from its
	// popover, with the preview, the diff and the backup of the server; the sheet beside the matrix shows the detail of the
	// selected row. matrix.ts makes the rows and their locks, drafts.ts holds the record of a cell. An explanation loads
	// when the Guide of its row opens. Only the local address (`edit`) has controls and the snapshot button.
	import { onMount, tick, untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import {
		getConfiguratrExplanation,
		getConfiguratrInventory,
		takeSnapshot,
		type SaveKind,
		type ConfiguratrInventory
	} from '../client/configuratr.ts';
	import {
		cancelDraft, cellBusy, draftText, editCell, finishRead, finishSave, isChanged, openDraft, previewDraft, previewed,
		sendDraft, shownGroups, startRead, startSave, type CellRecords, type Draft, type DraftValue
	} from './drafts.ts';
	import { markdownRenderer } from './markdown.ts';
	import { findCell, type Cell, type Row } from './matrix.ts';
	import Matrix from './Matrix.svelte';
	import Sheet from './Sheet.svelte';
	import type { Editing, ExplanationState, Tab } from './types.ts';

	let { first }: { first: ConfiguratrInventory } = $props();

	let data = $state.raw<ConfiguratrInventory>(untrack(() => first));
	let records = $state.raw<CellRecords>({});
	const groups = $derived(shownGroups(data, records));
	// The harnesses of the edition whose skills are links into the kit: each one but Pi.
	const linked = $derived(data.harnesses.filter(({ id }) => id !== 'pi').map(({ id }) => data.harnessLabels[id] ?? id));
	const rows = $derived(groups.flatMap((group) => group.rows));

	// ---------------------------------------------------------------------------
	// The sheet: the selected row, its tab and its explanations
	// ---------------------------------------------------------------------------
	// The width at which the sheet slides over the matrix (the same value in configuratr.css).
	const narrow = new MediaQuery('max-width: 900px', false);
	let selected = $state<string | null>(null);
	let tab = $state<Tab>('values');
	const row = $derived(rows.find((one) => one.id === selected) ?? null);
	let explained = $state<Record<string, ExplanationState>>({});
	const render = markdownRenderer();

	async function explain(id: string) {
		const known = untrack(() => explained[id]);
		if (known && known.kind !== 'error') return;
		explained[id] = { kind: 'loading' };
		const answer = await getConfiguratrExplanation(id);
		if (!answer.ok) {
			explained[id] = { kind: 'error', message: `The explanation did not load: ${answer.error.message}` };
			return;
		}
		// The renderer can fail to load: the guide then shows as text.
		const html = answer.value.guide ? await render(answer.value.guide).catch(() => null) : null;
		explained[id] = { kind: 'ok', value: answer.value, html };
	}

	$effect(() => {
		if (tab === 'guide' && row) for (const id of row.explain) void explain(id);
	});

	function select(next: Row) {
		// Hand the draft to the sheet without cancelling it.
		openId = null;
		// A module has nothing to edit: its text is the detail.
		if (next.id !== selected) tab = next.section === 'modules' ? 'guide' : 'values';
		selected = next.id;
	}

	function closeSheet() {
		const id = selected;
		selected = null;
		void tick().then(() => document.getElementById(`row:${id}`)?.focus());
	}

	// The anchor of the address: a group of the matrix (#skills, #group-core), or an explanation (#x-<name>), which opens
	// in the sheet of its module or of the first row that names it.
	async function reveal() {
		let id: string;
		try {
			id = decodeURIComponent(location.hash.slice(1));
		} catch {
			return;
		}
		const found = rows.find((one) => one.id === `module:${id.slice(2)}`) ?? rows.find((one) => one.explain[0] === id);
		if (id.startsWith('x-') && found) {
			select(found);
			tab = 'guide';
		}
		await tick();
		document.getElementById(id.startsWith('x-') ? `row:${found?.id}` : id)?.scrollIntoView({ block: 'start' });
	}

	onMount(() => {
		if (!narrow.current && rows[0]) select(rows[0]);
		if (location.hash) void reveal();
	});

	// ---------------------------------------------------------------------------
	// The edits: the record of each cell (drafts.ts). The page owns the shared notice and the order of the reads
	// ---------------------------------------------------------------------------
	// The failed saves of a row that is gone: no cell shows them.
	const missing = $derived(
		Object.values(records).filter((record) => record.failure && cellBusy(record) && !findCell(groups, record.at))
	);
	let openId = $state<string | null>(null);
	// The result of the latest save.
	let notice = $state.raw<{ id: string; kind: SaveKind; note: string } | null>(null);
	let readBack = $state('');
	// The drafts that a read removed. Only the owner closes this notice: the next read can follow at once.
	let gone = $state.raw<string[]>([]);
	let reading = $state(false);
	let readError = $state<string | null>(null);
	const timers = new Map<string, ReturnType<typeof setTimeout>>();

	// A resize can turn the docked sheet into a modal while a popover is open.
	$effect(() => {
		if (narrow.current && row) openId = null;
	});

	async function check(draft: Draft) {
		clearTimeout(timers.get(draft.cell.id));
		const view = await previewDraft(draft, data.skillsVersion ?? '');
		records = previewed(records, draft, view);
	}

	function dismiss() {
		readBack = '';
		notice = null;
	}

	function change(cell: Cell, value: DraftValue) {
		const next = editCell(records, cell, value);
		if (!next) return;
		records = next;
		dismiss();
		clearTimeout(timers.get(cell.id));
		const draft = records[cell.id]?.draft;
		// A typed value waits for the end of the typing.
		const typed = !!draft && ['text', 'number', 'role'].includes(draft.control.kind);
		if (draft) timers.set(cell.id, setTimeout(() => void check(draft), typed ? 300 : 0));
	}

	function cancel(id: string) {
		if (records[id]?.pending?.kind === 'save') return;
		if (openId === id) openId = null;
		clearTimeout(timers.get(id));
		records = cancelDraft(records, id);
	}

	let saveGeneration = 0;
	async function save(id: string) {
		const draft = records[id]?.draft;
		const next = startSave(records, id);
		if (!draft || !next) return;
		const mine = ++saveGeneration;
		records = next;
		const result = await sendDraft(draft);
		records = finishSave(records, id, result);
		if (!result.ok) return;
		if (openId === id) openId = null;
		// Only the latest save owns the shared notice. A failure stays on its cell.
		if (mine === saveGeneration) notice = { id, kind: result.kind, note: result.note };
		await reload();
	}

	// Read the inventory again and put each draft on the new values. Only the latest read counts.
	let reloadGeneration = 0;
	async function reload() {
		const mine = ++reloadGeneration;
		reading = true;
		const atStart = (records = startRead(records));
		const next = await getConfiguratrInventory();
		if (mine !== reloadGeneration) return;
		reading = false;
		if (!next.ok) {
			readError = `The page did not load again: ${next.error.message}`;
			return;
		}
		readError = null;
		const done = finishRead(records, atStart, next.value);
		const matches = done.matches.map((id) => records[id].name);
		data = next.value;
		records = done.records;
		if (openId !== null && done.matches.includes(openId)) openId = null;
		for (const draft of done.recheck) void check(draft);
		readBack = matches.length ? `${matches.join(', ')}: The file now holds your value.` : '';
		if (done.removed.length) gone = [...gone, ...done.removed.map(draftText)];
	}

	const editing: Editing = {
		get records() {
			return records;
		},
		get openId() {
			return openId;
		},
		get saved() {
			return notice?.kind === 'saved' ? notice : null;
		},
		get reading() {
			return reading;
		},
		get readError() {
			return readError;
		},
		change,
		cancel,
		save: (id) => void save(id),
		recheck: () => void reload()
	};

	function openCell(next: Row, cell: Cell) {
		if (!narrow.current && selected !== null) select(next);
		openId = cell.id;
		// One click on a switch is the change itself: the popover opens with its diff.
		const draft = records[cell.id]?.draft ?? openDraft(cell);
		if (draft?.control.kind === 'switch' && !isChanged(draft)) change(cell, draft.start !== true);
	}

	// A changed popover stays open on an outside press, except when moving to the docked sheet.
	function pressed(event: PointerEvent) {
		if (openId === null || !(event.target instanceof Element)) return;
		if (event.target.closest('.cfm-pop, .cfm-cell')) return;
		if (event.target.closest('.cfm-sheet') || !isChanged(records[openId]?.draft)) openId = null;
	}

	// Escape cancels a draft only inside its popover. A modal sheet handles its own Escape.
	function escaped(event: KeyboardEvent) {
		if (event.key !== 'Escape' || event.defaultPrevented || openId === null || (narrow.current && row)) return;
		if (event.target instanceof Element && event.target.closest('.cfm-pop')) cancel(openId);
		else openId = null;
	}

	// ---------------------------------------------------------------------------
	// The snapshot button of the local page
	// ---------------------------------------------------------------------------
	let snapBusy = $state(false);
	let snapText = $state<string | null>(null);

	async function snapshot() {
		snapBusy = true;
		snapText = 'Uploading the snapshot...';
		try {
			snapText = await takeSnapshot();
		} finally {
			snapBusy = false;
		}
	}

	const utc = (time: string) => time.replace('T', ' ').replace('Z', ' UTC');
	// The state line of the snapshot button (snapshot_html of configuratr_page.py).
	const snapState = $derived.by(() => {
		const button = data.snapshotButton;
		if (!button) return '';
		const last = button.last ? `Last snapshot ${utc(button.last)}.` : 'No snapshot yet.';
		const failed = button.error ? ` The last upload failed: ${button.error}` : '';
		return `${last}${failed} ${
			button.slug
				? `It replaces the artifact ${button.slug}; each save of this page makes one too.`
				: 'No snapshot slug is set: the button makes a new artifact, and a save makes none.'
		}`;
	});
	const anchors = $derived(groups.filter((group) => !group.sub));
</script>

<svelte:window onpointerdown={pressed} onkeydown={escaped} onhashchange={() => void reveal()} />

<main class="cfg">
	<header class="cfm-top">
		<h1>Configuratr</h1>
		<p>
			<span>Host <strong>{data.host}</strong></span>
			<span>Inventory read {data.time}</span>
			{#each data.hosts as host (host.name)}
				{#if 'url' in host}
					<span>Other host <a href={host.url} rel="noopener noreferrer" data-sveltekit-reload>{host.name}</a></span>
				{:else if host.state !== 'ok'}
					<span>Other host {host.name}: no snapshot ({host.state === 'archived' ? 'archived' : 'not in this store'})</span>
				{:else}
					<span
						>Other host <a href="/v/{host.slug}" data-sveltekit-reload>{host.name}</a>, snapshot {host.time ? utc(host.time) : 'time unknown'}</span
					>
				{/if}
			{/each}
		</p>
		{#if data.edit && data.snapshotButton}
			<button type="button" class="cfm-btn" title={snapState} disabled={snapBusy} onclick={snapshot}>Save snapshot</button>
		{/if}
	</header>
	{#if snapText !== null}<p class="cfm-note" role="status">{snapText}</p>{/if}
	{#if !data.edit}<p class="cfm-note">Edits work only on the local address of Servr. This page is read-only.</p>{/if}
	{#if data.note}<p class="cfm-alert">{data.note}</p>{/if}
	{#if data.inventoryError}<p class="cfm-alert" role="status">{data.inventoryError}</p>{/if}
	{#if data.catalog !== 'ok'}<p class="cfm-alert">The catalog config/catalog.json is {data.catalog}.</p>{/if}
	{#if readError}
		<p class="cfm-alert" role="alert">
			{readError}
			<button type="button" class="cfm-btn" disabled={reading} onclick={editing.recheck}>Reload</button>
		</p>
	{/if}
	{#if gone.length}
		<p class="cfm-alert" role="alert">
			An earlier reload removed these drafts, because the page could not write their cells at that time: {gone.join(', ')}.
			<button type="button" class="cfm-btn" onclick={() => (gone = [])}>Close</button>
		</p>
	{/if}
	{#if missing.length}
		<p class="cfm-alert" role="alert">
			{missing.map(({ name, failure }) => `${name}: ${failure?.note}`).join(' ')}
			<button type="button" class="cfm-btn" disabled={reading} onclick={editing.recheck}>Reload</button>
		</p>
	{/if}
	<nav class="cfm-jump" aria-label="Groups of the matrix">
		{#each anchors as group (group.id)}<a href="#{group.id}">{group.title}</a>{/each}
	</nav>

	<div class="cfm-split" class:cfm-docked={row !== null}>
		<Matrix {groups} harnesses={data.harnesses} labels={data.harnessLabels} {selected} {editing} onOpen={openCell} onClose={() => (openId = null)} onSelect={select} />
		{#if row}
			<Sheet
				{row}
				{tab}
				modal={narrow.current}
				{readBack}
				harnesses={data.harnesses}
				labels={data.harnessLabels}
				{editing}
				explanations={data.explanations}
				{explained}
				onTab={(next) => (tab = next)}
				onClose={closeSheet}
			/>
		{/if}
	</div>

	<details class="cfm-help">
		<summary>How a save works</summary>
		<ul>
			<li>Save now writes one entry. Servr keeps a backup copy beside a settings file (<code>&lt;name&gt;.bak-&lt;time&gt;</code>), then replaces the file in one step.</li>
			<li>A harness reads its settings at its start, so a new session gets the change.{#if 'claude' in data.harnessLabels}{' '}Claude Code applies most keys to a running session too, but not <code>model</code>.{/if}</li>
			<li>
				{#if linked.length}A skill of {linked.join(' or ')} is a link into the kit. Off removes the link and writes the name into an off record, so an install does not add the link again.{' '}{/if}For Pi, a save writes one <code>+</code> or <code>-</code> entry in the <code>skills</code> list of the profile.
			</li>
			{#if data.skillsOff}<li>{data.skillsOff}</li>{/if}
			{#if data.edit && data.snapshotButton}<li>{snapState}</li>{/if}
		</ul>
	</details>

	{#if notice || readBack}
		<div
			class="cfm-toast"
			class:cfm-ok={notice?.kind === 'saved'}
			class:cfm-error={notice?.kind === 'partial'}
			role={notice?.kind === 'partial' ? 'alert' : 'status'}
		>
			<span>{notice?.kind === 'saved' ? '✓ ' : ''}{notice?.note} {readBack}</span>
			<button type="button" class="cfm-btn" onclick={dismiss}>Close</button>
		</div>
	{/if}
</main>
