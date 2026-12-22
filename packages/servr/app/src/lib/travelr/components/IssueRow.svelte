<script lang="ts">
	import type { TravelrIssue, TravelrProposal } from '../../client/travelr.ts';
	import { formatDateShort, plural } from '../format.ts';
	import IssueLink from './IssueLink.svelte';
	import SourceRef from './SourceRef.svelte';

	let { issue, drafts = [] }: { issue: TravelrIssue; drafts?: readonly TravelrProposal[] } = $props();
	const dateShort = $derived(formatDateShort(issue.updatedAt) || issue.updatedAt);
	const staleClass = $derived(
		issue.stale?.kind === 'merged'
			? 'reason-merged'
			: issue.stale?.kind === 'drift'
				? 'reason-drift'
				: 'reason-inactive'
	);
</script>

<li class="issue-row" data-stale={issue.stale?.kind}>
	<div class="issue-row-main">
		<IssueLink href={issue.href} number={issue.number} />
		<span class="issue-state-pill {issue.state}">{issue.state}</span>
		<span class="issue-title">{issue.title}</span>
		{#if issue.proposedLink}
			<span class="proposed-link-tag">proposed link</span>
		{/if}
		{#each issue.labels as label (label)}
			<span class="issue-label">{label}</span>
		{/each}
		{#each drafts as draft}
			<span class="prop-kind" class:kind-close={draft.kind === 'close with evidence'}
				class:kind-rewrite={draft.kind === 'new text'}>Draft: {draft.kind}</span>
		{/each}
		<span class="mute">
			{plural(issue.comments, 'comment')}
			{#if dateShort}
				· <time datetime={issue.updatedAt}>updated {dateShort}</time>
			{/if}
		</span>
	</div>
	{#if issue.stale}
		<div class="issue-stale-line">
			<span class="stale-badge {staleClass}">Stale</span>
			<span>{issue.stale.reason}</span>
			{#if issue.stale.detail}
				<span class="mute">- {issue.stale.detail}</span>
			{/if}
			<SourceRef source={issue.stale.evidence} />
		</div>
	{/if}
</li>
