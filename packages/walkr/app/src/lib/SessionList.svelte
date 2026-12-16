<script lang="ts">
	import type { ChromeActions, ChromeState } from './chrome.ts';

	let {
		chrome,
		actions,
		onSelect
	}: {
		chrome: ChromeState;
		actions: ChromeActions | null;
		onSelect: (sessionId: string) => void;
	} = $props();
</script>

<aside class="cmp-list" id="list" aria-label="Sessions, waiting first">
	<div class="cmp-list-tools">
		<input
			type="search"
			id="search"
			placeholder="Search sessions"
			aria-label="Search sessions by title, origin, workflow or ID"
			autocomplete="off"
			spellcheck="false"
			value={chrome.query}
			oninput={(event) => actions?.setQuery(event.currentTarget.value)}
		/>
		<div class="cmp-list-views" role="group" aria-label="Show">
			<button type="button" id="listActive" class="btn-ghost" aria-pressed={!chrome.archiveView} onclick={() => actions?.setArchiveView(false)}>Sessions</button>
			<button type="button" id="listArchived" class="btn-ghost" aria-pressed={chrome.archiveView} onclick={() => actions?.setArchiveView(true)}>Archived</button>
		</div>
	</div>
	<ol id="sessions">
		{#each chrome.rows as row (row.data.session)}
			<li>
				<button
					type="button"
					data-session={row.data.session}
					data-type={row.data.type}
					data-phase={row.data.phase}
					aria-current={row.current ? 'true' : undefined}
					aria-label={row.label}
					onclick={() => onSelect(row.data.session)}
				>
					<span class="cmp-row-top">
						<span class="cmp-phase">{row.phaseLabel}</span>
						{#if row.isNew}<span class="cmp-badge">New</span>{/if}
						<span class="cmp-type" data-type={row.data.type} data-workflow={row.workflow ?? undefined}>{row.chip}</span>
						{#if row.round}<span class="cmp-round">{row.round}</span>{/if}
					</span>
					<span class="cmp-row-title">{row.title}</span>
					{#if row.origin}<span class="cmp-row-origin" title={row.origin}>{row.origin}</span>{/if}
					<span class="cmp-row-meta">{row.meta}</span>
				</button>
				{#if row.actions.length}
					<div class="cmp-row-actions" role={row.question ? 'group' : undefined} aria-label={row.question || undefined}>
						{#if row.question}<p class="cmp-row-question">{row.question}</p>{/if}
						{#each row.actions as one (one.act)}
							<button
								type="button"
								class="btn-ghost"
								data-act={one.act}
								aria-label={one.name}
								disabled={chrome.managing}
								onclick={() => actions?.rowAction(row.data.session, one.act)}
							>{one.label}</button>
						{/each}
					</div>
				{/if}
			</li>
		{/each}
	</ol>
	<p id="empty" hidden={chrome.rows.length > 0}>{chrome.emptyText}</p>
	<div class="cmp-list-foot">
		<p id="rowCount" role="status">{chrome.rowCount}</p>
		<button type="button" id="more" class="btn-ghost" hidden={!chrome.canMore} onclick={() => actions?.loadMore()}>Load more</button>
	</div>
</aside>
