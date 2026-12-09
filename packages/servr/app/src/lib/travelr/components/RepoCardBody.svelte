<script lang="ts">
	import type { TravelrRepoCard, TravelrWorkstream } from '../../client/travelr.ts';
	import {
		ACTIVE_STAGE_INDEX,
		ACTIVE_STAGES,
		formatAge,
		formatCompactAge,
		formatDateShort,
		formatExact,
		plural,
		stageMeta
	} from '../format.ts';
	import IssueRow from './IssueRow.svelte';
	import SourceRef from './SourceRef.svelte';

	let { card }: { card: TravelrRepoCard } = $props();

	const activeRows = $derived(card.workstreams.filter((w) => w.stage !== 'parked' && w.stage !== 'dropped'));
	const offRows = $derived(card.workstreams.filter((w) => w.stage === 'parked' || w.stage === 'dropped'));
	const offHeading = $derived.by(() => {
		const hasParked = offRows.some((w) => w.stage === 'parked');
		const hasDropped = offRows.some((w) => w.stage === 'dropped');
		if (hasParked && hasDropped) return `Parked and dropped (${offRows.length})`;
		if (hasDropped) return `Dropped (${offRows.length})`;
		return `Parked (${offRows.length})`;
	});

	function issuesReadText(): string {
		const { state, readAt } = card.issuesRead;
		if (state === 'error') {
			return readAt ? `Last read failed · issues read ${formatAge(readAt)}` : 'Last read failed';
		}
		if (state === 'no-token') return 'Issues are not read: no token';
		if (state === 'no-tracker') return 'Issues are not read: no tracker setting';
		if (state === 'not-read') return 'Issues are not read yet';
		if (readAt) return `Issues read ${formatAge(readAt)}`;
		return '';
	}

	function renderWorkstreamStageIndex(ws: TravelrWorkstream): number {
		return ACTIVE_STAGE_INDEX[ws.stage] ?? 0;
	}
</script>

{#snippet workstreamItem(ws: TravelrWorkstream, isOffTrack: boolean)}
	{@const meta = stageMeta(ws.stage)}
	{@const idx = renderWorkstreamStageIndex(ws)}
	{@const msDate = formatDateShort(ws.milestoneDate || ws.updatedAt)}
	{@const otherRepos = ws.repos.filter((rn) => rn !== card.repo.name)}
	<li class="ws-item" class:is-parked={ws.stage === 'parked'} class:is-dropped={ws.stage === 'dropped'}>
		<div class="ws-row">
			<div>
				<div class="ws-title-line">
					<span class="ws-name">{ws.title}</span>
					<span class="mini-repo-tag">{ws.initiativeName}</span>
					{#if otherRepos.length > 0}
						<span class="ws-cross-tag">also in {otherRepos.join(', ')}</span>
					{/if}
					<span class="ws-stage-inline stage-{meta.slug}">{meta.label}</span>
					{#if ws.stageNote}
						<span class="stage-note-pill">{ws.stageNote}</span>
					{/if}
				</div>
				{#if ws.purpose}
					<p class="ws-purpose">{ws.purpose}</p>
				{/if}
				{#if ws.nextStep}
					<p class="ws-next"><strong>Next:</strong> {ws.nextStep}</p>
				{/if}
			</div>
			{#if isOffTrack}
				<div class="parked-track" class:is-dropped={ws.stage === 'dropped'} role="img" aria-label="Stage: {ws.stage}">
					<span class="parked-pill" class:is-dropped={ws.stage === 'dropped'}>{meta.label}</span>
				</div>
			{:else}
				<div class="stage-track" role="img" aria-label="Stage: {ws.stage} ({idx + 1} of {ACTIVE_STAGES.length})">
					{#each ACTIVE_STAGES as stop, i (stop.key)}
						<span
							class="track-stop"
							class:is-passed={i < idx}
							class:is-current={i === idx}
							title="{stop.label}{i === idx ? ' (current)' : ''}"
						></span>
					{/each}
				</div>
			{/if}
			<div class="ws-milestone">
				<span>{ws.milestone || 'No milestone recorded'}</span>
				<SourceRef source={ws.milestoneSource} />
				{#if msDate}
					<div><time datetime={msDate}>{msDate}</time></div>
				{/if}
			</div>
		</div>
		{#if ws.issues.length > 0}
			{@const staleCount = ws.issues.filter((iss) => iss.stale !== null).length}
			<details class="group-toggle">
				<summary>
					{plural(ws.issues.length, 'issue')}{#if staleCount > 0}{' · '}<span class="ws-issues-stale">{staleCount} stale</span>{/if}
				</summary>
				<ul class="issue-rows" aria-label="Issues on {ws.title}">
					{#each ws.issues as iss (`${iss.repo}#${iss.number}`)}
						<IssueRow issue={iss} />
					{/each}
				</ul>
			</details>
		{/if}
	</li>
{/snippet}

{#if card.repo.isFailed && card.latestSession}
	<div class="card-alert alert-danger" role="status">
		<strong>
			Update failed {formatAge(card.latestSession.endedAt)} ({formatExact(card.latestSession.endedAt)}).
		</strong>
		{#if card.latestSession.outcome}
			<span> {card.latestSession.outcome}</span>
		{/if}
	</div>
{:else if card.repo.isQuiet && card.repo.lastSessionAt}
	<div class="card-alert">
		<strong>No coordinator session for {formatCompactAge(card.repo.lastSessionAt)}.</strong>
		<span> Last session {formatExact(card.repo.lastSessionAt)}.</span>
	</div>
{/if}

{#if card.workstreams.length === 0}
	<p class="empty-state">No workstreams recorded for this repository yet.</p>
{:else}
	{#if activeRows.length > 0}
		<ul class="ws-rows">
			{#each activeRows as ws (ws.id)}
				{@render workstreamItem(ws, false)}
			{/each}
		</ul>
	{/if}

	{#if offRows.length > 0}
		<details class="group-toggle">
			<summary>{offHeading}</summary>
			<ul class="ws-rows">
				{#each offRows as ws (ws.id)}
					{@render workstreamItem(ws, true)}
				{/each}
			</ul>
		</details>
	{/if}
{/if}

{#if card.unsortedIssues.length > 0}
	<details class="group-toggle">
		<summary>Unsorted issues ({card.unsortedIssues.length})</summary>
		<ul class="issue-rows" aria-label="Unsorted issues in {card.repo.name}">
			{#each card.unsortedIssues as iss (`${iss.repo}#${iss.number}`)}
				<IssueRow issue={iss} />
			{/each}
		</ul>
	</details>
{/if}

<div class="card-foot">
	<span><span class="field-label">Next</span>{card.repo.nextStep}</span>
	{#if issuesReadText()}
		<span>{issuesReadText()}</span>
	{/if}
</div>
