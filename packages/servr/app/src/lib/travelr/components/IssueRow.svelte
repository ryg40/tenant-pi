<script lang="ts">
	import type { TravelrIssue } from '../../client/travelr.ts';
	import { formatDateShort, isExternalHref, plural, safeHref } from '../format.ts';
	import SourceRef from './SourceRef.svelte';

	let { issue }: { issue: TravelrIssue } = $props();
	const href = $derived(safeHref(issue.href));
	const dateShort = $derived(formatDateShort(issue.updatedAt) || issue.updatedAt);
	const staleClass = $derived(
		issue.stale?.kind === 'merged'
			? 'reason-merged'
			: issue.stale?.kind === 'drift'
				? 'reason-drift'
				: 'reason-inactive'
	);
</script>

<li class="issue-row">
	<div class="issue-row-main">
		{#if href}
			<a
				class="issue-num-link"
				{href}
				target={isExternalHref(href) ? '_blank' : undefined}
				rel={isExternalHref(href) ? 'noopener noreferrer' : undefined}
			>
				#{issue.number}
			</a>
		{:else}
			<span class="issue-num-plain">#{issue.number}</span>
		{/if}
		<span class="issue-state-pill {issue.state}">{issue.state}</span>
		<span class="issue-title">{issue.title}</span>
		{#if issue.proposedLink}
			<span class="proposed-link-tag">proposed link</span>
		{/if}
		{#each issue.labels as label (label)}
			<span class="issue-label">{label}</span>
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
