<script lang="ts">
	import { refreshAll } from '$app/navigation';
	import { privateTitle } from '../../../../lib/client/session-guard.ts';
	import { listTravelrProposals, type TravelrIssue, type TravelrWorkstream } from '../../../../lib/client/travelr.ts';
	import { hasIssueSnapshot, horizon } from '../../../../lib/travelr/derive.ts';
	import { formatAge, formatExact, plural } from '../../../../lib/travelr/format.ts';
	import IssueLink from '../../../../lib/travelr/components/IssueLink.svelte';
	import RepoMatrix from '../../../../lib/travelr/components/RepoMatrix.svelte';
	import '../../../../lib/travelr/travelr.css';

	let { data } = $props();
	const card = $derived(data.card.ok ? data.card.value : null);
	let proposals = $derived(data.proposals);
	let retryingFor = $state.raw<typeof data.proposals | null>(null);
	const retrying = $derived(retryingFor === data.proposals);
	const groups = $derived(card && horizon(card, proposals.ok ? proposals.value.items : []));

	async function retryProposals() {
		const initial = data.proposals;
		retryingFor = initial;
		const result = await listTravelrProposals();
		// The same page component can now show another repository with its own retry.
		if (retryingFor !== initial) return;
		retryingFor = null;
		if (initial === data.proposals) proposals = result;
	}
</script>

<svelte:head>
	<title>{privateTitle(`${data.name} - Travelr - servr`)}</title>
</svelte:head>

{#snippet step(workstream: TravelrWorkstream, issues: readonly TravelrIssue[])}
	<li>
		<a href="#track-{encodeURIComponent(workstream.id)}">{workstream.title}</a>{#if workstream.nextStep && workstream.nextStep !== 'unknown'}: {workstream.nextStep}{/if}
		{#each issues as issue}
			{' '}<IssueLink href={issue.href} number={issue.number} />
		{/each}
	</li>
{/snippet}

{#if !data.card.ok}
	<a class="back-link" href="/travelr/repos">&larr; All repositories</a>
	<section class="surface-panel">
		<h1>{data.name}</h1>
		<p class="error-state" role="alert">
			{data.card.error.message}
			<button type="button" class="action-btn" onclick={() => refreshAll()}>Retry</button>
		</p>
	</section>
{:else if card && groups}
	{@const repo = card.repo}
	{@const read = card.issuesRead}
	{@const available = hasIssueSnapshot(read)}
	<header class="travelr-head">
		<a href="/travelr/repos">&larr; All repositories</a>
		<h1 class="travelr-title card-name">{repo.name}</h1>
		{#if repo.isFailed}
			<span class="repo-status-pill failed">Update failed</span>
		{:else if repo.isQuiet}
			<span class="repo-status-pill quiet">Quiet</span>
		{/if}
		{#if repo.lastSessionAt}
			<time class="repo-status-pill session-time" datetime={repo.lastSessionAt} title={formatExact(repo.lastSessionAt)}>
				Last session {formatAge(repo.lastSessionAt)}
			</time>
		{/if}
		{#if available && repo.staleCount}
			<span class="repo-stale-pill">{plural(repo.staleCount, 'stale issue')}</span>
		{/if}
		{#each repo.hosts as host (host)}
			<span class="host-chip">{host}</span>
		{/each}
		<span class="card-counts">
			{plural(repo.workstreamCount, 'workstream')} ·
			{#if available}
				{plural(repo.issueCount, 'issue record')} ({repo.unsortedIssueCount} unsorted)
			{:else}
				Issues unavailable
			{/if}
		</span>
	</header>

	{#if !available || (read.state && read.state !== 'ok')}
		<div class="page-stale" role="status">
			{#if read.state === 'error'}
				Last issue read failed.
			{:else if read.state === 'no-token'}
				No tracker token available.
			{:else if read.state === 'no-tracker'}
				No issue tracker configured.
			{:else if read.state === 'not-read'}
				Issues not read yet.
			{:else}
				Issue read status unknown.
			{/if}
			{#if read.readAt}
				Showing the snapshot from <time datetime={read.readAt}>{formatExact(read.readAt)}</time>.
			{/if}
		</div>
	{/if}

	{#if !proposals.ok}
		<p class="error-state" role="alert">
			Drafts unavailable. {proposals.error.message}
			<button type="button" class="action-btn" disabled={retrying} onclick={retryProposals}>
				{retrying ? 'Loading...' : 'Retry'}
			</button>
		</p>
	{/if}

	<section class="horizon" aria-label="Next steps">
		<article class="horizon-card now">
			<h2>
				Now · {proposals.ok ? 'Merged & drafts' : 'Merged'}
				{#if available}<span>{plural(groups.now.length, 'issue')}</span>{/if}
			</h2>
			<ul>
				{#each groups.now as issue}
					<li>
						<IssueLink href={issue.href} number={issue.number} />
						{issue.title}
						{#if issue.stale?.kind === 'merged'}<strong> · Merged</strong>{/if}
						{#each groups.draftsFor(issue) as draft}{' · '}Draft: {draft.kind}{/each}
					</li>
				{:else}
					{#if !available}
						<li>Issues unavailable.</li>
					{:else}
						<li>{proposals.ok ? 'No open issues marked merged or with drafts.' : 'No open issues marked merged.'}</li>
					{/if}
				{/each}
			</ul>
		</article>
		<article class="horizon-card">
			<h2>In flight · Next steps <span>{groups.inFlight.length} active</span></h2>
			<ul>
				{#each groups.inFlight as item}
					{@render step(item.workstream, item.issues)}
				{:else}
					<li>No workstreams in progress.</li>
				{/each}
			</ul>
		</article>
		<article class="horizon-card later">
			<h2>
				Up next · Planned, ideas &amp; unsorted
				<span>{available ? plural(groups.upNext.length + groups.unsorted.length, 'item') : plural(groups.upNext.length, 'workstream')}</span>
			</h2>
			<ul>
				{#each groups.upNext as item}
					{@render step(item.workstream, item.issues)}
				{/each}
				{#each groups.unsorted as issue}
					<li>Unsorted <IssueLink href={issue.href} number={issue.number} />: {issue.title}</li>
				{/each}
				{#if !available && !groups.unsorted.length}
					<li>Unsorted issues unavailable.</li>
				{:else if !groups.upNext.length && !groups.unsorted.length}
					<li>No other planned work, ideas or unsorted issues.</li>
				{/if}
			</ul>
		</article>
	</section>

	<RepoMatrix {card} draftsFor={groups.draftsFor} />
{/if}
