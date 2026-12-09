<script lang="ts">
	import { formatAge, formatCompactAge, formatExact, plural } from '../../../../lib/travelr/format.ts';
	import RepoCardBody from '../../../../lib/travelr/components/RepoCardBody.svelte';
	import '../../../../lib/travelr/travelr.css';

	let { data } = $props();
</script>

<svelte:head>
	<title>{data.name} - Travelr - servr</title>
</svelte:head>

<a class="back-link" href="/travelr/repos">&larr; All repositories</a>

{#if !data.card.ok}
	<section class="surface-panel">
		<h1>{data.name}</h1>
		<p class="error-state" role="alert">{data.card.error.message}</p>
	</section>
{:else}
	{@const repo = data.card.value.repo}
	<section class="surface-panel">
		<div class="card-head">
			<div class="card-ident">
				<h1 class="card-name">{repo.name}</h1>
				{#if repo.isFailed}
					<span class="repo-status-pill failed">Update failed</span>
				{:else if repo.isQuiet}
					<span class="repo-status-pill quiet">
						Quiet · {repo.lastSessionAt ? formatCompactAge(repo.lastSessionAt) : 'no session'}
					</span>
				{:else}
					<span class="repo-status-pill active">Moved {formatAge(repo.lastSessionAt)}</span>
				{/if}
				{#if repo.staleCount > 0}
					<span class="repo-stale-pill">{plural(repo.staleCount, 'stale issue')}</span>
				{/if}
				<span class="card-counts">
					{plural(repo.workstreamCount, 'workstream')} · {plural(repo.issueCount, 'issue')}
				</span>
			</div>
			<div class="card-meta-top">
				{#each repo.hosts as host (host)}
					<span class="host-chip">{host}</span>
				{/each}
				{#if repo.lastSessionAt}
					<time datetime={repo.lastSessionAt} title="Last session {formatExact(repo.lastSessionAt)}">
						Last session {formatAge(repo.lastSessionAt)}
					</time>
				{/if}
			</div>
		</div>
		<RepoCardBody card={data.card.value} />
	</section>
{/if}
