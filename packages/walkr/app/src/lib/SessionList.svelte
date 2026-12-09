<script lang="ts">
	import type { SessionRowView } from './chrome.ts';

	let {
		rows,
		onSelect
	}: {
		rows: SessionRowView[];
		onSelect: (sessionId: string) => void;
	} = $props();
</script>

<aside class="cmp-list" id="list" aria-label="Sessions, newest first">
	<ol id="sessions">
		{#each rows as row (row.data.session)}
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
			</li>
		{/each}
	</ol>
	<p id="empty" hidden={rows.length > 0}>No session yet.</p>
</aside>
