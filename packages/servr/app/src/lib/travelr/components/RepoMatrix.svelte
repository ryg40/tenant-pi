<script lang="ts">
	import type { TravelrIssue, TravelrProposal, TravelrRepoCard, TravelrWorkstream } from '../../client/travelr.ts';
	import { hasIssueSnapshot } from '../derive.ts';
	import { ACTIVE_STAGE_INDEX, ACTIVE_STAGES, formatDateShort, formatExact, stageMeta } from '../format.ts';
	import IssueRow from './IssueRow.svelte';
	import SourceRef from './SourceRef.svelte';
	import StageLegend from './StageLegend.svelte';

	let { card, draftsFor }: {
		card: TravelrRepoCard;
		draftsFor: (issue: TravelrIssue) => readonly TravelrProposal[];
	} = $props();
	const active = $derived(card.workstreams.filter((ws) => ACTIVE_STAGE_INDEX[ws.stage] !== undefined));
	const offTrack = $derived(card.workstreams.filter((ws) => ACTIVE_STAGE_INDEX[ws.stage] === undefined));
	const read = $derived(card.issuesRead);
	const available = $derived(hasIssueSnapshot(read));
</script>

{#snippet issueList(issues: readonly TravelrIssue[], label: string)}
	<ul class="issue-rows" aria-label={label}>
		{#each issues as issue (`${issue.repo}#${issue.number}`)}
			<IssueRow {issue} drafts={draftsFor(issue)} />
		{:else}
			<li class="panel-meta">{available ? 'No issues linked to this workstream here.' : 'Issues unavailable.'}</li>
		{/each}
	</ul>
{/snippet}

{#snippet tracks(workstreams: readonly TravelrWorkstream[])}
	<ul class="matrix-tracks">
		{#each workstreams as ws (ws.id)}
			{@const idx = ACTIVE_STAGE_INDEX[ws.stage]}
			{@const stage = stageMeta(ws.stage)}
			{@const date = formatDateShort(ws.updatedAt)}
			<li class="matrix-row" data-color={ws.initiativeColor} data-stage={ws.stage} id="track-{encodeURIComponent(ws.id)}">
				<div class="matrix-spine" aria-hidden="true">
					<svg width="30" height="24" viewBox="0 0 30 24">
						<path d="M9 12H28" stroke="var(--init-bar, var(--dash))" stroke-width="2" />
						<circle cx="19" cy="12" r="4" fill="var(--init-bar, var(--dash))" stroke="var(--card)" />
					</svg>
				</div>
				<div>
					<div class="ws-title-line">
						<h3>{ws.title}</h3>
						<a class="mini-repo-tag" href="/travelr/initiatives/{encodeURIComponent(ws.initiative)}">{ws.initiativeName}</a>
						{#each ws.repos.filter((name) => name !== card.repo.name) as other (other)}
							<a class="tree-repo-tag is-cross" href="/travelr/repos/{encodeURIComponent(other)}">Also in {other}</a>
						{/each}
						{#if ws.stageNote}<span class="stage-note-pill">{ws.stageNote}</span>{/if}
					</div>
					{#if ws.purpose}<p class="ws-purpose">{ws.purpose}</p>{/if}
				</div>
				<div>
					{#if idx === undefined}
						<span class="tree-stage-pill stage-{stage.slug}">{stage.label}</span>
					{:else}
						<div class="matrix-stops" role="img" aria-label="Stage: {stage.label}">
							{#each ACTIVE_STAGES as stop, i (stop.key)}
								<span class:is-current={i === idx} class:is-passed={i < idx}>{stop.label}</span>
							{/each}
						</div>
					{/if}
					<div class="ws-milestone">
						{ws.milestone || 'No milestone recorded'}
						<SourceRef source={ws.milestoneSource} />
					</div>
				</div>
				<div>
					<div class="matrix-next">
						<strong>Next:</strong> {ws.nextStep && ws.nextStep !== 'unknown' ? ws.nextStep : 'Not recorded'}
					</div>
					{#if date}
						<time datetime={ws.updatedAt} title={formatExact(ws.updatedAt)}>Moved {date}</time>
					{/if}
				</div>
				{@render issueList(ws.issues, `Issues for ${ws.title}`)}
			</li>
		{/each}
	</ul>
{/snippet}

<section class="surface-panel repo-matrix" aria-labelledby="matrix-heading">
	<div class="panel-head">
		<h2 id="matrix-heading">Stage tracks &amp; issues</h2>
		<span class="panel-meta">
			{#if read.readAt}
				Issues read <time datetime={read.readAt}>{formatExact(read.readAt)}</time>
			{:else if !available}
				Issues unavailable
			{/if}
		</span>
	</div>
	<StageLegend />
	{#if card.workstreams.length}
		<div class="matrix-table">
			<div class="matrix-head" aria-hidden="true">
				<span>Tree</span><span>Workstream &amp; purpose</span><span>Stage &amp; milestone</span><span>What's next</span>
			</div>
			{#if active.length}{@render tracks(active)}{/if}
			{#if offTrack.length}
				<h3 class="matrix-divider">Off track ({offTrack.length})</h3>
				{@render tracks(offTrack)}
			{/if}
		</div>
	{:else}
		<p class="empty-state">No workstreams recorded for this repository yet.</p>
	{/if}
	{#if card.unsortedIssues.length}
		<h3 class="matrix-divider">Unsorted{#if available}{' '}({card.unsortedIssues.length}){/if}</h3>
		{@render issueList(card.unsortedIssues, 'Unsorted issues')}
	{/if}
</section>
