<script lang="ts">
	import { refreshAll } from '$app/navigation';
	import { tick, type Component } from 'svelte';
	import type { ApiError } from '../../lib/client/http.ts';
	import {
		getTravelrRepo,
		listTravelrProposals,
		listTravelrSessions,
		listTravelrStaleIssues,
		type TravelrInitiative,
		type TravelrIssue,
		type TravelrRepoCard,
		type TravelrSession
	} from '../../lib/client/travelr.ts';
	import { hasIssueSnapshot, mergedOpen, sessionInitiative } from '../../lib/travelr/derive.ts';
	import { formatAge, formatCompactAge, formatExact, plural } from '../../lib/travelr/format.ts';
	import InitiativeInspector from '../../lib/travelr/components/InitiativeInspector.svelte';
	import IssueLink from '../../lib/travelr/components/IssueLink.svelte';
	import RepoCardBody from '../../lib/travelr/components/RepoCardBody.svelte';
	import SessionRow from '../../lib/travelr/components/SessionRow.svelte';
	import SourceRef from '../../lib/travelr/components/SourceRef.svelte';
	import '../../lib/travelr/travelr.css';

	let { data } = $props();

	type LoadSlot<T> = { state: 'loading' } | { state: 'ok'; value: T } | { state: 'error'; error: ApiError };
	let repoCards = $state<Record<string, LoadSlot<TravelrRepoCard>>>({});
	let selected = $state<string | null>(null);
	const summary = $derived(data.summary.ok ? data.summary.value : null);
	const failed = $derived(summary?.repos.filter((repo) => repo.isFailed) ?? []);
	const still = $derived(summary?.initiatives.filter((init) => !init.isUnsorted && init.stateWord === 'still').length ?? 0);
	let stale = $derived(summary?.counts.staleIssues ? listTravelrStaleIssues() : null);
	let proposals = $derived(summary?.counts.proposals ? listTravelrProposals() : null);

	async function inspect(id: string) {
		selected = id;
		await tick();
		const inspector = document.getElementById('sec-initiatives');
		inspector?.focus({ preventScroll: true });
		inspector?.scrollIntoView({ block: 'start' });
	}

	// Keep the virtual list out of the first page load.
	let extraSessions = $state<TravelrSession[]>([]);
	let sessionsCursor = $state<string | null | undefined>(undefined);
	let sessionsLoading = $state(false);
	let sessionsError = $state<ApiError | null>(null);
	let VirtualSessionsComp = $state<Component<{
		items: readonly TravelrSession[];
		previous: TravelrSession;
		initiativeFor: (session: TravelrSession) => TravelrInitiative | null;
		inspect: (id: string) => void;
	}> | null>(null);

	const loaded = $derived([...(summary?.sessions ?? []), ...extraSessions]);
	const nextCursor = $derived(sessionsCursor === undefined ? summary?.sessionsNext : sessionsCursor);

	function initiativeFor(session: TravelrSession) {
		return summary ? sessionInitiative(session, summary.initiatives, loaded, !!nextCursor) : null;
	}

	async function openRepo(name: string, open: boolean) {
		const slot = repoCards[name];
		if (!open || (slot && slot.state !== 'error')) return;
		repoCards = { ...repoCards, [name]: { state: 'loading' } };
		const result = await getTravelrRepo(name);
		repoCards = {
			...repoCards,
			[name]: result.ok ? { state: 'ok', value: result.value } : { state: 'error', error: result.error }
		};
	}

	async function loadMoreSessions() {
		if (!nextCursor || sessionsLoading) return;
		sessionsLoading = true;
		sessionsError = null;
		try {
			const [mod, result] = await Promise.all([
				VirtualSessionsComp ? Promise.resolve(null) : import('../../lib/travelr/components/VirtualSessions.svelte'),
				listTravelrSessions(nextCursor)
			]);
			if (mod) VirtualSessionsComp = mod.default;
			if (result.ok) {
				extraSessions = [...extraSessions, ...result.value.items];
				sessionsCursor = result.value.next;
			} else {
				sessionsError = result.error;
			}
		} catch (error) {
			sessionsError = {
				kind: 'network',
				message: error instanceof Error && error.message ? error.message : 'Failed to load sessions view.'
			};
		} finally {
			sessionsLoading = false;
		}
	}
</script>

<svelte:head>
	<title>Travelr - servr</title>
</svelte:head>

{#if !data.summary.ok}
	<section class="surface-panel">
		<h1>Travelr</h1>
		{#if data.summary.error.code === 'NO_DATA'}
			<p class="empty-state">No session is processed yet.</p>
		{:else if data.summary.error.kind === 'login'}
			<p class="error-state" role="alert">
				Session expired. <a href="/login?next=/travelr" data-sveltekit-reload>Log in</a> to view Travelr.
			</p>
		{:else}
			<p class="error-state" role="alert">
				{data.summary.error.message}
				<button type="button" class="action-btn" onclick={() => refreshAll()}>Retry</button>
			</p>
		{/if}
	</section>
{:else if summary}
	<nav class="travelr-head" aria-label="On this page">
		<h1 class="travelr-title">Travelr</h1>
		<span class="panel-meta">
			{summary.counts.initiatives - still} moving · {still} still
			{#if summary.generatedAt}
				· <time datetime={summary.generatedAt} title={formatExact(summary.generatedAt)}>
					Updated {formatAge(summary.generatedAt)}
				</time>
			{/if}
		</span>
		<div class="facts-strip">
			<a href="#sec-sessions">{plural(summary.counts.sessions, 'session')}</a>
			<a href="#sec-initiatives">{plural(summary.counts.initiatives, 'initiative')}</a>
			<a href="#sec-repos">{plural(summary.counts.repos, 'repo')}</a>
			<span>{plural(summary.counts.workstreams, 'branch', 'branches')}</span>
			<span>{plural(summary.counts.issues, 'issue record')}</span>
			<a href="#sec-proposals" class:fact-warn={!!(summary.counts.staleIssues || summary.counts.failedSessions)}>
				{summary.counts.staleIssues} stale · {plural(summary.counts.failedSessions, 'failed session')} · {plural(summary.counts.proposals, 'draft')}
			</a>
			<a href="/travelr/repos">All repositories</a>
		</div>
	</nav>

	{#if summary.pageStale}
		<div class="page-stale" role="status">
			Page data is stale: last refreshed {formatAge(summary.generatedAt)} ({formatExact(summary.generatedAt)}).
		</div>
	{/if}

	<div class="workspace-grid">
		<div class="workspace-side">
			{#snippet pin(issues: readonly TravelrIssue[])}
				{#if failed.length || issues.length}
					<section class="action-pin" aria-labelledby="pin-heading">
						<h2 id="pin-heading">Needs attention now</h2>
						{#each failed as repo (repo.name)}
							<div class="pin-row">
								<strong>Update failed</strong>
								<a class="repo-pill" href="/travelr/repos/{encodeURIComponent(repo.name)}">{repo.name}</a>
								{#if repo.lastSessionAt}
									<time datetime={repo.lastSessionAt} title={formatExact(repo.lastSessionAt)}>
										{formatAge(repo.lastSessionAt)}
									</time>
								{/if}
							</div>
						{/each}
						{#if issues.length}
							<div class="pin-row">
								<strong>{issues.length} merged but still open</strong>
								{#each issues as issue}
									<IssueLink href={issue.href} repo={issue.repo} number={issue.number} />
								{/each}
							</div>
						{/if}
					</section>
				{/if}
			{/snippet}
			{#await stale}
				{@render pin([])}
				<p class="loading-note">Checking merged issues...</p>
			{:then result}
				{@render pin(result?.ok ? mergedOpen(result.value.items) : [])}
				{#if result && !result.ok}
					<p class="error-state" role="alert">
						Cannot check merged issues. {result.error.message}
						<button type="button" class="action-btn" onclick={() => stale = listTravelrStaleIssues()}>Retry</button>
					</p>
				{/if}
			{/await}

			<section id="sec-sessions" class="surface-panel" aria-labelledby="sessions-heading">
				<div class="panel-head">
					<h2 id="sessions-heading">Activity chronicle</h2>
					<span class="panel-meta">UTC</span>
				</div>
				{#if !summary.sessions.length}
					<p class="empty-state">No session is processed yet.</p>
				{:else}
					<ol class="session-list">
						{#each summary.sessions as session, i (session.sessionKey + session.endedAt)}
							<SessionRow {session} previous={summary.sessions[i - 1]} initiative={initiativeFor(session)} {inspect} />
						{/each}
					</ol>
					{#if summary.sessionsNext}
						<details class="sessions-more" ontoggle={(event) => {
							if (event.currentTarget.open && !extraSessions.length) void loadMoreSessions();
						}}>
							<summary>Earlier sessions ({summary.counts.sessions - summary.sessions.length} more)</summary>
							{#if extraSessions.length && VirtualSessionsComp}
								<VirtualSessionsComp items={extraSessions} previous={summary.sessions[summary.sessions.length - 1]}
									{initiativeFor} {inspect} />
							{/if}
							{#if sessionsError}<p class="error-state" role="alert">{sessionsError.message}</p>{/if}
							{#if nextCursor}
								<div class="load-more-bar">
									<button type="button" class="action-btn" disabled={sessionsLoading} onclick={loadMoreSessions}>
										{sessionsLoading ? 'Loading...' : sessionsError ? 'Retry' : 'Load next 50'}
									</button>
									<span class="mute">
										Showing {loaded.length} of {summary.counts.sessions}
									</span>
								</div>
							{/if}
						</details>
					{/if}
				{/if}
			</section>

			<section id="sec-proposals" class="surface-panel" aria-labelledby="proposals-heading">
				<div class="panel-head">
					<h2 id="proposals-heading">Stale issues &amp; drafts</h2>
					<span class="panel-meta">Read-only · {plural(summary.counts.proposals, 'draft')}</span>
				</div>
				{#await stale then result}
					{#if result?.ok}
						<div class="stale-reasons-grid">
							<div class="stale-stat reason-merged"><strong>{result.value.counts.merged}</strong> Merged</div>
							<div class="stale-stat reason-inactive">
								<strong>{result.value.counts.inactive}</strong> Quiet {result.value.staleIssueDays}d+
							</div>
							<div class="stale-stat reason-drift"><strong>{result.value.counts.drift}</strong> Text drift</div>
						</div>
						<details class="group-toggle">
							<summary>Show {plural(result.value.items.length, 'stale issue')}</summary>
							<ul class="stale-quick-list">
								{#each result.value.items as issue}
									<li class="stale-quick-item">
										<IssueLink href={issue.href} repo={issue.repo} number={issue.number} />
										{issue.stale?.reason ?? ''}
									</li>
								{/each}
							</ul>
						</details>
					{:else if !result}
						<p class="empty-state">No stale issues flagged.</p>
					{:else}
						<p class="error-state">
							Stale issues unavailable.
							<button type="button" class="action-btn" onclick={() => stale = listTravelrStaleIssues()}>Retry</button>
						</p>
					{/if}
				{/await}
				{#await proposals}
					<p class="loading-note">Loading drafts...</p>
				{:then result}
					{#if result && !result.ok}
						<p class="error-state" role="alert">
							Cannot load drafts. {result.error.message}
							<button type="button" class="action-btn" onclick={() => proposals = listTravelrProposals()}>Retry</button>
						</p>
					{:else if result?.ok && result.value.items.length}
						<ol class="proposal-list">
							{#each result.value.items as prop (prop.id)}
								<li class="proposal-card">
									<div class="prop-top">
										<span class="prop-kind" class:kind-close={prop.kind === 'close with evidence'}
											class:kind-rewrite={prop.kind === 'new text'}>{prop.kind}</span>
										<IssueLink href={prop.issueHref} repo={prop.repo} number={prop.issueNumber} />
										<SourceRef source={prop.evidence} />
									</div>
									<details class="group-toggle">
										<summary>{prop.issueTitle || 'Read draft'}</summary>
										<p class="prop-reason">Reason: {prop.staleReason}</p>
										<blockquote class="prop-draft">{prop.draftLines}</blockquote>
									</details>
								</li>
							{/each}
						</ol>
						<p class="panel-meta">A coordinator posts a draft only on your word.</p>
					{:else}
						<p class="empty-state">No proposed tracker updates.</p>
					{/if}
				{/await}
			</section>
		</div>
		<InitiativeInspector initiatives={summary.initiatives} {selected} {inspect} staleIssueDays={summary.staleIssueDays} />
	</div>

	<section id="sec-repos" class="surface-panel" aria-labelledby="repos-heading">
		<div class="panel-head">
			<h2 id="repos-heading">Repositories and stage tracks</h2>
			<a href="/travelr/repos">All repositories</a>
			<span class="panel-meta">
				{plural(summary.counts.repos, 'repository', 'repositories')} ·
				{plural(summary.counts.workstreams, 'workstream')} ·
				{plural(summary.counts.issues, 'issue record')}
			</span>
		</div>

		{#if summary.repos.length === 0}
			<p class="empty-state">No repositories recorded yet.</p>
		{:else}
			<div class="repo-list">
				{#each summary.repos as repo (repo.name)}
					{@const cardSlot = repoCards[repo.name]}
					<article class="repo-card" class:update-failed={repo.isFailed}>
						<div class="card-head">
							<div class="card-ident">
								<h3 class="card-name">
									<a href="/travelr/repos/{encodeURIComponent(repo.name)}">{repo.name}</a>
								</h3>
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
									{plural(repo.workstreamCount, 'workstream')} ·
									{#if cardSlot?.state === 'ok' && !hasIssueSnapshot(cardSlot.value.issuesRead)}
										Issues unavailable
									{:else}
										{plural(repo.issueCount, 'issue record')}
										{#if repo.unsortedIssueCount > 0} · {repo.unsortedIssueCount} unsorted{/if}
									{/if}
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
								{:else}
									<span>No session recorded</span>
								{/if}
							</div>
						</div>

						<p class="card-next"><span class="field-label">Next</span>{repo.nextStep}</p>

						<details
							class="group-toggle repo-card-details"
							ontoggle={(e) => openRepo(repo.name, (e.currentTarget as HTMLDetailsElement).open)}
						>
							<summary>Stage tracks and issues</summary>
							{#if !cardSlot || cardSlot.state === 'loading'}
								<p class="loading-note">Loading repository card...</p>
							{:else if cardSlot.state === 'error'}
								<p class="error-state" role="alert">
									{cardSlot.error.message}
									<button type="button" class="action-btn" onclick={() => openRepo(repo.name, true)}>Retry</button>
								</p>
							{:else}
								<RepoCardBody card={cardSlot.value} />
							{/if}
						</details>
					</article>
				{/each}
			</div>
		{/if}
	</section>
{/if}
