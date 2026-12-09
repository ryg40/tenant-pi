<script lang="ts">
	// The Configuratr app page: the kit of this host in five sections (Modules, Settings, Skills, Models,
	// Explanations), the markup and the rules of the classic page (configuratr_page.py and web/configuratr.js). A
	// section opens on demand: the first view draws the Modules section only. Each explanation loads when it opens.
	// On the local address (`edit`) the page has the edit forms, the skills boxes, the Herdr forms, the snapshot button
	// and the review dialog; after a save it reads the inventory again, as the classic page loads again.
	import { onMount, tick, untrack, type Snippet } from 'svelte';
	import {
		confirmSave,
		getConfiguratrExplanation,
		getConfiguratrInventory,
		reviewChange,
		reviewSkills,
		takeSnapshot,
		type ChangeBody,
		type ConfiguratrInventory,
		type ReviewView,
		type SkillChange
	} from '../client/configuratr.ts';
	import Explanation from './Explanation.svelte';
	import HerdrForm from './HerdrForm.svelte';
	import { markdownRenderer } from './markdown.ts';
	import SettingsCard from './SettingsCard.svelte';
	import SkillsTable from './SkillsTable.svelte';
	import { SECTIONS, sectionOf, type ExplanationState, type SectionId } from './types.ts';

	let { first }: { first: ConfiguratrInventory } = $props();

	let data = $state.raw<ConfiguratrInventory>(untrack(() => first));
	// A new value after each read of the inventory: the forms and the boxes start again at the values of the files.
	let generation = $state(0);
	let reloadNote = $state<string | null>(null);

	// ---------------------------------------------------------------------------
	// The sections and the explanations, on demand
	// ---------------------------------------------------------------------------
	let opened = $state<Record<SectionId, boolean>>({
		modules: true,
		settings: false,
		skills: false,
		models: false,
		explanations: false
	});
	let explainOpen = $state<Record<string, boolean>>({});
	let explained = $state<Record<string, ExplanationState>>({});
	const render = markdownRenderer();
	// The read of each explanation that is on the way: a second open waits for the same read.
	const loads = new Map<string, Promise<void>>();

	function loadExplanation(id: string): Promise<void> {
		const known = loads.get(id);
		if (known) return known;
		const load = readExplanation(id).finally(() => loads.delete(id));
		loads.set(id, load);
		return load;
	}

	async function readExplanation(id: string) {
		explained[id] = { kind: 'loading' };
		const answer = await getConfiguratrExplanation(id);
		if (!answer.ok) {
			explained[id] = { kind: 'error', message: `The explanation did not load: ${answer.error.message}` };
			return;
		}
		let html: string | null = null;
		if (answer.value.guide) {
			try {
				html = await render(answer.value.guide);
			} catch {
				html = null;
			}
		}
		explained[id] = { kind: 'ok', value: answer.value, html };
	}

	function openExplanation(id: string, open: boolean): Promise<void> {
		explainOpen[id] = open;
		const known = explained[id];
		if (open && (!known || known.kind !== 'ok')) return loadExplanation(id);
		return Promise.resolve();
	}

	// An anchor of the page opens its section (and its explanation) before the browser scrolls to it. The promise
	// ends when the text of the explanation is in the page; null for an id of no part of the page.
	function reveal(id: string): Promise<void> | null {
		const section = sectionOf(id);
		if (!section) return null;
		opened[section] = true;
		if (section === 'explanations' && data.explanations.some((item) => item.id === id)) return openExplanation(id, true);
		return Promise.resolve();
	}

	function anchorOf(href: string | null): string | null {
		if (!href?.startsWith('#')) return null;
		try {
			return decodeURIComponent(href.slice(1));
		} catch {
			return null;
		}
	}

	// A click on an in-page link: Svelte draws the opened part in a microtask, before the default action scrolls.
	function clicked(event: MouseEvent) {
		const link = (event.target as Element | null)?.closest?.('a[href^="#"]');
		const id = anchorOf(link?.getAttribute('href') ?? null);
		if (id) void reveal(id);
	}

	// The anchor of the address (at the start, and after each change of the fragment): open its part, scroll to it,
	// and scroll again when the text of its explanation came in, unless the fragment changed in that time.
	async function revealAndScroll(hash: string) {
		const id = anchorOf(hash);
		const loaded = id ? reveal(id) : null;
		if (!id || !loaded) return;
		await tick();
		document.getElementById(id)?.scrollIntoView();
		await loaded;
		await tick();
		if (location.hash === hash) document.getElementById(id)?.scrollIntoView();
	}

	onMount(() => {
		void revealAndScroll(location.hash);
		const changed = () => void revealAndScroll(location.hash);
		window.addEventListener('hashchange', changed);
		// The capture phase: before the router of SvelteKit and before the default action of the link.
		document.addEventListener('click', clicked, true);
		return () => {
			window.removeEventListener('hashchange', changed);
			document.removeEventListener('click', clicked, true);
		};
	});

	// ---------------------------------------------------------------------------
	// The review dialog: preview, then Save with the version of the preview
	// ---------------------------------------------------------------------------
	let dialog: HTMLDialogElement | undefined = $state();
	let view = $state.raw<ReviewView>({ path: '', lines: [], note: '', pending: null });
	let saving = $state(false);
	let saved = false;

	async function show(next: Promise<ReviewView>) {
		view = { ...view, pending: null };
		view = await next;
		if (dialog && !dialog.open) dialog.showModal();
	}

	const onReview = (body: ChangeBody) => void show(reviewChange(body));
	const onSkills = (changes: SkillChange[], version: string) => void show(reviewSkills(changes, version));

	async function confirm() {
		const pending = view.pending;
		if (!pending || saving) return;
		saving = true;
		const result = await confirmSave(pending);
		saving = false;
		if (result.ok) {
			view = result.view;
			saved = true;
		} else {
			// The refusal of the server (for example: the file changed after the preview). The form keeps its value.
			view = { ...view, note: result.note };
		}
	}

	async function reload() {
		const next = await getConfiguratrInventory();
		if (next.ok) {
			data = next.value;
			generation += 1;
			reloadNote = null;
		} else {
			reloadNote = `The page did not load again: ${next.error.message}`;
		}
	}

	function closed() {
		view = { ...view, pending: null };
		if (!saved) return;
		saved = false;
		void reload();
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
		return button.error ? `${last} The last upload failed: ${button.error}` : last;
	});
	const levels = $derived(data.choices?.levels ?? []);
</script>

{#snippet head(id: SectionId, label: string)}
	<h2>
		<button type="button" class="cfg-open" aria-expanded={opened[id]} onclick={() => (opened[id] = !opened[id])}
			>{label}</button
		>
	</h2>
{/snippet}

{#snippet table(heads: readonly string[], body: Snippet)}
	<div class="cfg-scroll">
		<table class="cfg-table">
			<thead>
				<tr>
					{#each heads as cell (cell)}<th scope="col">{cell}</th>{/each}
				</tr>
			</thead>
			<tbody>{@render body()}</tbody>
		</table>
	</div>
{/snippet}

<main class="cfg">
	<p class="cfg-facts">
		<span>Host <strong>{data.host}</strong></span>
		<span>Inventory read {data.time}</span>
		{#each data.hosts as host (host.name)}
			{#if 'url' in host}
				<span
					>Other host <a href={host.url} rel="noopener noreferrer" data-sveltekit-reload><strong>{host.name}</strong></a
					></span
				>
			{:else if host.state !== 'ok'}
				<span
					>Other host <strong>{host.name}</strong>: no snapshot ({host.state === 'archived'
						? 'archived'
						: 'not in this store'})</span
				>
			{:else}
				<span
					>Other host <a href="/v/{host.slug}" data-sveltekit-reload><strong>{host.name}</strong></a> snapshot {host.time
						? utc(host.time)
						: 'time unknown'}</span
				>
			{/if}
		{/each}
	</p>
	<nav class="cfg-toc" aria-label="Page sections">
		{#each SECTIONS as section (section.id)}<a href="#{section.id}">{section.label}</a>{/each}
	</nav>
	{#if data.note}<p class="cfg-alert">{data.note}</p>{/if}
	{#if reloadNote}<p class="cfg-alert" role="status">{reloadNote}</p>{/if}
	{#if data.edit && data.snapshotButton}
		{@const button = data.snapshotButton}
		<div class="cfg-snapshot">
			<button type="button" id="cfg-snapshot" disabled={snapBusy} onclick={snapshot}>Save snapshot</button>
			<p class="cfg-note" id="cfg-snapshot-note" role="status">
				{#if snapText !== null}
					{snapText}
				{:else if button.slug}
					{snapState} It replaces the artifact <code>{button.slug}</code>; each save of this page makes one too.
				{:else}
					{snapState} No snapshot slug is set: the button makes a new artifact, and a save makes none.
				{/if}
			</p>
		</div>
	{/if}

	{#key generation}
		<section class="cfg-section" id="modules">
			{@render head('modules', 'Modules')}
			{#if opened.modules}
				{#if data.inventoryError}<p class="cfg-alert" role="status">{data.inventoryError}</p>{/if}
				{#if data.catalog !== 'ok'}<p class="cfg-alert">The catalog config/catalog.json is {data.catalog}.</p>{/if}
				{#each data.groups as group, index (index)}
					<section class="cfg-group" id="group-{group.id ?? ''}">
						<h3>{group.title ?? ''}</h3>
						{#snippet rows()}
							{#each group.items as item (item.name)}
								<tr>
									<td><a href="#{item.explain}">{item.title}</a> <code>{item.name}</code></td>
									<td><span class="cfg-state cfg-{item.kind}">{item.state}</span></td>
									<td>{item.installed ?? ''}</td>
									<td>{item.pinned ?? ''}</td>
								</tr>
							{/each}
						{/snippet}
						{@render table(['Item', 'State', 'Installed', 'Pinned'], rows)}
					</section>
				{/each}
			{/if}
		</section>

		<section class="cfg-section" id="settings">
			{@render head('settings', 'Settings')}
			{#if opened.settings}
				{#if data.edit}
					<p class="cfg-note cfg-edit-note">
						A harness reads its settings at start, so a new session gets the change. Claude Code also applies most
						keys to a running session; it reads <code>model</code> and <code>modelSettings</code> only at start. Review
						shows the changed entry; on Save, Servr keeps a backup copy beside the file
						(<code>&lt;name&gt;.bak-&lt;time&gt;</code>) and then replaces the file in one step. <code>packages</code>,
						<code>extensions</code>, <code>skills</code> and <code>enabledPlugins</code> load code at the next start,
						so they stay read-only here; the boxes of the Skills section write single entries of <code>skills</code>.
					</p>
				{:else}
					<p class="cfg-note">Edits work only on the local address of Servr.</p>
				{/if}
				<div class="cfg-cards" class:cfg-editing={data.edit}>
					{#each data.settings as block (block.harness)}
						<SettingsCard {block} edit={data.edit} {levels} {onReview} />
					{/each}
				</div>
			{/if}
		</section>

		<section class="cfg-section" id="skills">
			{@render head('skills', 'Skills')}
			{#if opened.skills}
				<SkillsTable
					skills={data.skills}
					labels={data.harnessLabels}
					version={data.edit ? (data.skillsVersion ?? null) : null}
					skillsOff={data.skillsOff ?? null}
					onReview={onSkills}
				/>
			{/if}
		</section>

		<section class="cfg-section" id="models">
			{@render head('models', 'Models')}
			{#if opened.models}
				<p class="cfg-note">
					The Herdr roles come from <code>{data.modelsFile.path}</code>{data.modelsFile.state === 'ok'
						? ''
						: `: the file is ${data.modelsFile.state}`}.
				</p>
				{#snippet modelRows()}
					{#each data.models as row, index (index)}
						<tr>
							<td>{row.source}</td>
							<td>{row.role}</td>
							<td><a href="#{row.explain}">{row.harness ?? ''}</a></td>
							<td>{#if row.model === null}<span class="cfg-none">not set</span>{:else}<code>{row.model}</code>{/if}</td>
							<td>{row.thinking ?? ''}</td>
						</tr>
					{/each}
				{/snippet}
				{@render table(['Source', 'Role', 'Harness', 'Model', 'Thinking'], modelRows)}
				{#if data.edit && data.modelsFile.state === 'ok' && data.choices}
					<div class="cfg-edits">
						<HerdrForm
							kind="cell"
							choices={data.choices}
							labels={data.harnessLabels}
							current={data.modelsFile.current ?? []}
							{onReview}
						/>
						<HerdrForm
							kind="slot"
							choices={data.choices}
							labels={data.harnessLabels}
							current={data.modelsFile.current ?? []}
							{onReview}
						/>
					</div>
					<p class="cfg-note">
						Slot 1 wins over the reviewer cell of the same harness (and Claude account); slots 2 to 4 are extra
						reviewer inputs. A new Herdr pane reads the table at its start.
					</p>
				{/if}
			{/if}
		</section>

		<section class="cfg-section" id="explanations">
			{@render head('explanations', 'Explanations')}
			{#if opened.explanations}
				{#each data.explanations as item (item.id)}
					<Explanation
						{item}
						open={explainOpen[item.id] ?? false}
						state={explained[item.id]}
						onToggle={() => openExplanation(item.id, !(explainOpen[item.id] ?? false))}
					/>
				{/each}
			{/if}
		</section>
	{/key}

	{#if data.edit}
		<dialog id="cfg-review" class="cfg-review" aria-labelledby="cfg-review-title" bind:this={dialog} onclose={closed}>
			<h2 id="cfg-review-title">Review the change</h2>
			<p class="cfg-path"><code id="cfg-review-path">{view.path}</code></p>
			<pre id="cfg-review-diff" class="cfg-diff" hidden={view.lines.length === 0}>{#each view.lines as [sign, text], index (index)}<span
						class={sign === '+' ? 'cfg-add' : 'cfg-del'}>{`${sign} ${text}\n`}</span
					>{/each}</pre>
			<p id="cfg-review-note" role="status">{view.note}</p>
			<div class="cfg-review-actions">
				<button type="button" id="cfg-confirm" hidden={view.pending === null} disabled={saving} onclick={confirm}
					>Save</button
				>
				<button type="button" id="cfg-cancel" onclick={() => dialog?.close()}>Close</button>
			</div>
		</dialog>
	{/if}
</main>
