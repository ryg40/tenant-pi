<script lang="ts">
	import type { ApiError } from '../../../lib/client/http.ts';
	import { getTravelrRepo, type TravelrRepoCard } from '../../../lib/client/travelr.ts';
	import { formatAge, formatCompactAge, formatExact, plural } from '../../../lib/travelr/format.ts';
	import RepoCardBody from '../../../lib/travelr/components/RepoCardBody.svelte';
	import '../../../lib/travelr/travelr.css';

	let { data } = $props();

	type LoadSlot<T> = { state: 'loading' } | { state: 'ok'; value: T } | { state: 'error'; error: ApiError };
	let cards = $state<Record<string, LoadSlot<TravelrRepoCard>>>({});

	async function openRepo(name: string, open: boolean) {
		const slot = cards[name];
		if (!open || (slot && slot.state !== 'error')) return;
		cards = { ...cards, [name]: { state: 'loading' } };
		const result = await getTravelrRepo(name);
		cards = {
			...cards,
			[name]: result.ok ? { state: 'ok', value: result.value } : { state: 'error', error: result.error }
		};
	}
</script>

<svelte:head>
	<title>Repositories - Travelr - servr</title>
</svelte:head>

<a class="back-link" href="/travelr">&larr; Back to Travelr overview</a>

{#if !data.summary.ok}
	<section class="surface-panel">
		<h1>Repositories</h1>
		<p class="error-state" role="alert">{data.summary.error.message}</p>
	</section>
{:else}
	<section class="surface-panel">
		<div class="panel-head">
			<h1>Repositories</h1>
			<span class="panel-meta">
				{plural(data.summary.value.repos.length, 'repository', 'repositories')} ·
				{plural(data.summary.value.counts.workstreams, 'workstream')}
			</span>
		</div>

		{#if data.summary.value.repos.length === 0}
			<p class="empty-state">No repositories recorded yet.</p>
		{:else}
			<div class="repo-list">
				{#each data.summary.value.repos as repo (repo.name)}
					{@const slot = cards[repo.name]}
					<article class="repo-card" class:update-failed={repo.isFailed}>
						<div class="card-head">
							<div class="card-ident">
								<h2 class="card-name">
									<a href="/travelr/repos/{encodeURIComponent(repo.name)}">{repo.name}</a>
								</h2>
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
						<p class="card-next"><span class="field-label">Next</span>{repo.nextStep}</p>
						<details
							class="group-toggle repo-card-details"
							ontoggle={(e) => openRepo(repo.name, (e.currentTarget as HTMLDetailsElement).open)}
						>
							<summary>Stage tracks and issues</summary>
							{#if !slot || slot.state === 'loading'}
								<p class="loading-note">Loading repository card...</p>
							{:else if slot.state === 'error'}
								<p class="error-state" role="alert">{slot.error.message}</p>
							{:else}
								<RepoCardBody card={slot.value} />
							{/if}
						</details>
					</article>
				{/each}
			</div>
		{/if}
	</section>
{/if}
