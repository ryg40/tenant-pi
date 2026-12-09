<script lang="ts">
	import type { Component } from 'svelte';
	import type { ApiError } from '../../lib/client/http.ts';
	import {
		getTravelrInitiative,
		getTravelrRepo,
		listTravelrProposals,
		listTravelrSessions,
		listTravelrStaleIssues,
		type TravelrInitiativeTree,
		type TravelrProposals,
		type TravelrRepoCard,
		type TravelrSession,
		type TravelrStaleIssues
	} from '../../lib/client/travelr.ts';
	import {
		formatAge,
		formatCompactAge,
		formatDateShort,
		formatExact,
		isExternalHref,
		plural,
		safeHref,
		stageMeta,
		stateMeta
	} from '../../lib/travelr/format.ts';
	import InitiativeTree from '../../lib/travelr/components/InitiativeTree.svelte';
	import RepoCardBody from '../../lib/travelr/components/RepoCardBody.svelte';
	import SessionRow from '../../lib/travelr/components/SessionRow.svelte';
	import SourceRef from '../../lib/travelr/components/SourceRef.svelte';
	import '../../lib/travelr/travelr.css';

	let { data } = $props();

	type LoadSlot<T> = { state: 'loading' } | { state: 'ok'; value: T } | { state: 'error'; error: ApiError };

	let trees = $state<Record<string, LoadSlot<TravelrInitiativeTree>>>({});
	let repoCards = $state<Record<string, LoadSlot<TravelrRepoCard>>>({});
	let staleSlot = $state<LoadSlot<TravelrStaleIssues> | null>(null);
	let proposalsSlot = $state<LoadSlot<TravelrProposals> | null>(null);

	// On-demand sessions pagination + lazy virtual list component
	let extraSessions = $state<TravelrSession[]>([]);
	let sessionsCursor = $state<string | null | undefined>(undefined);
	let sessionsLoading = $state(false);
	let sessionsError = $state<ApiError | null>(null);
	let VirtualSessionsComp = $state<Component<{ items: readonly TravelrSession[] }> | null>(null);

	const summary = $derived(data.summary.ok ? data.summary.value : null);
	const movingCount = $derived(
		summary ? summary.initiatives.filter((b) => !b.isUnsorted && b.stateWord !== 'still').length : 0
	);
	const stillCount = $derived(
		summary ? summary.initiatives.filter((b) => !b.isUnsorted && b.stateWord === 'still').length : 0
	);
	const remainingSessions = $derived(
		summary ? Math.max(0, summary.counts.sessions - summary.sessions.length) : 0
	);

	async function openInitiative(id: string, open: boolean) {
		const slot = trees[id];
		if (!open || (slot && slot.state !== 'error')) return;
		trees = { ...trees, [id]: { state: 'loading' } };
		const result = await getTravelrInitiative(id);
		trees = {
			...trees,
			[id]: result.ok ? { state: 'ok', value: result.value } : { state: 'error', error: result.error }
		};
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

	async function openStale(open: boolean) {
		if (!open || (staleSlot && staleSlot.state !== 'error')) return;
		staleSlot = { state: 'loading' };
		const result = await listTravelrStaleIssues();
		staleSlot = result.ok ? { state: 'ok', value: result.value } : { state: 'error', error: result.error };
	}

	async function openProposals(open: boolean) {
		if (!open || (proposalsSlot && proposalsSlot.state !== 'error')) return;
		proposalsSlot = { state: 'loading' };
		const result = await listTravelrProposals();
		proposalsSlot = result.ok ? { state: 'ok', value: result.value } : { state: 'error', error: result.error };
	}

	async function loadMoreSessions() {
		if (!summary || sessionsLoading) return;
		const cursor = sessionsCursor === undefined ? summary.sessionsNext : sessionsCursor;
		if (!cursor) return;
		sessionsLoading = true;
		sessionsError = null;
		try {
			const [mod, result] = await Promise.all([
				VirtualSessionsComp ? Promise.resolve(null) : import('../../lib/travelr/components/VirtualSessions.svelte'),
				listTravelrSessions(cursor)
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

	async function openMoreSessions(open: boolean) {
		if (!open || extraSessions.length > 0 || sessionsLoading) return;
		await loadMoreSessions();
	}

	function proposalKindMeta(kind: string): { cls: string; label: string } {
		if (kind === 'close with evidence') return { cls: 'kind-close', label: 'Close with evidence' };
		if (kind === 'new text') return { cls: 'kind-rewrite', label: 'New text' };
		return { cls: 'kind-comment', label: 'Progress comment' };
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
			<p class="error-state" role="alert">{data.summary.error.message}</p>
		{/if}
	</section>
{:else if summary}
	<div class="travelr-head">
		<h1 class="travelr-title">Travelr</h1>
		<p class="facts-strip">
			<span>{plural(summary.counts.initiatives, 'initiative')}</span>
			<span>{plural(summary.counts.repos, 'repo')}</span>
			<span>{plural(summary.counts.workstreams, 'workstream')}</span>
			<span class="fact-strong">{plural(summary.counts.issues, 'issue')}</span>
			{#if summary.counts.staleIssues > 0}
				<span class="fact-stale">{summary.counts.staleIssues} stale</span>
			{/if}
			{#if summary.generatedAt}
				<span title="Page data built {formatExact(summary.generatedAt)}">
					Updated {formatAge(summary.generatedAt)}
				</span>
			{/if}
			{#if summary.counts.failedSessions > 0}
				<span class="fact-warn">{summary.counts.failedSessions} failed</span>
			{/if}
		</p>
	</div>

	<nav class="toc-bar" aria-label="On this page">
		<div class="toc-links">
			<span class="toc-label">Jump to</span>
			<a href="#sec-sessions">Recent sessions <span class="toc-count">{summary.counts.sessions}</span></a>
			<a href="#sec-initiatives">Initiatives &amp; trees <span class="toc-count">{summary.initiatives.length}</span></a>
			<a href="#sec-proposals">Proposed updates <span class="toc-count">{summary.counts.proposals}</span></a>
			<a href="#sec-repos">Repositories <span class="toc-count">{summary.counts.repos}</span></a>
			<a href="/travelr/repos">All repositories</a>
		</div>
		<div class="toc-cues">
			<span>{movingCount} goals moving, {stillCount} standing still</span>
			<a href="#sec-proposals">
				{plural(summary.counts.staleIssues, 'stale issue')} · {plural(summary.counts.proposals, 'draft')}
			</a>
		</div>
	</nav>

	{#if summary.pageStale}
		<div class="page-stale" role="status">
			Page data is stale: last refreshed {formatAge(summary.generatedAt)} ({formatExact(summary.generatedAt)}).
		</div>
	{/if}

	<section id="sec-sessions" class="surface-panel" aria-labelledby="sessions-heading">
		<div class="panel-head">
			<h2 id="sessions-heading">Recent sessions</h2>
			<span class="panel-meta">{plural(summary.counts.sessions, 'finished coordinator session')}</span>
			{#if summary.generatedAt}
				<div class="panel-actions">
					<span
						class="freshness-chip"
						class:is-stale={summary.pageStale || summary.counts.failedSessions > 0}
						title="Snapshot generated {formatExact(summary.generatedAt)}"
					>
						{#if summary.pageStale}
							Stale: updated {formatAge(summary.generatedAt)}
						{:else if summary.counts.failedSessions > 0}
							Updated {formatAge(summary.generatedAt)} ({summary.counts.failedSessions} failed)
						{:else}
							Updated {formatAge(summary.generatedAt)}
						{/if}
					</span>
				</div>
			{/if}
		</div>

		{#if summary.sessions.length === 0}
			<p class="empty-state">No session is processed yet.</p>
		{:else}
			<ol class="session-list">
				{#each summary.sessions as session (session.sessionKey + session.endedAt)}
					<SessionRow {session} />
				{/each}
			</ol>
			{#if summary.sessionsNext}
				<details
					class="sessions-more"
					ontoggle={(e) => openMoreSessions((e.currentTarget as HTMLDetailsElement).open)}
				>
					<summary>All earlier sessions ({remainingSessions} more)</summary>
					{#if sessionsError}
						<p class="error-state" role="alert">{sessionsError.message}</p>
					{/if}
					{#if extraSessions.length > 0 && VirtualSessionsComp}
						<VirtualSessionsComp items={extraSessions} />
					{:else if sessionsLoading}
						<p class="loading-note">Loading sessions...</p>
					{/if}
					{#if sessionsCursor}
						<div class="load-more-bar">
							<button type="button" class="action-btn" disabled={sessionsLoading} onclick={loadMoreSessions}>
								{sessionsLoading ? 'Loading...' : 'Load next 50'}
							</button>
							<span class="mute">
								Showing {summary.sessions.length + extraSessions.length} of {summary.counts.sessions}
							</span>
						</div>
					{/if}
				</details>
			{/if}
		{/if}
	</section>

	<div class="workspace-grid">
		<div class="workspace-main">
			<section id="sec-initiatives" class="surface-panel" aria-labelledby="initiatives-heading">
				<div class="panel-head">
					<h2 id="initiatives-heading">Initiatives and path trees</h2>
					<span class="panel-meta">{movingCount} moving, {stillCount} standing still</span>
				</div>
				<div class="initiatives-list">
					{#each summary.initiatives as init (init.id)}
						{@const badge = stateMeta(init.stateWord)}
						{@const treeSlot = trees[init.id]}
						<article class="init-block" data-color={init.color}>
							<div class="init-row">
								<div>
									<div class="init-title-line">
										<h3 class="init-name">
											<a href="/travelr/initiatives/{encodeURIComponent(init.id)}">{init.name}</a>
										</h3>
										{#if badge}
											<span class="init-status-badge {badge.slug}">{badge.label}</span>
										{/if}
									</div>
									{#if init.goal}
										<p class="init-summary">{init.goal}</p>
									{/if}
									{#if init.repos.length > 0}
										<div class="init-repos">
											{#each init.repos as repo (repo)}
												<span class="mini-repo-tag">{repo}</span>
											{/each}
										</div>
									{/if}
								</div>

								<div>
									<div class="init-progress-head">
										<span>
											{init.activeTotal > 0
												? `${init.landed} of ${init.activeTotal} active merged or released`
												: 'No active workstreams'}
										</span>
										<span class="init-ws-total">
											{plural(init.total, 'workstream')} · {plural(init.issueTotal, 'issue')}
										</span>
									</div>
									<div class="seg-bar" role="img" aria-label="{plural(init.total, 'workstream')} by stage">
										{#each init.stages as s (s.stage)}
											{#if s.count > 0}
												{@const sm = stageMeta(s.stage)}
												<span
													class="seg-cell seg-{sm.slug}"
													style:flex-grow={s.count}
													title="{s.count} {sm.label.toLowerCase()}"
												></span>
											{/if}
										{/each}
									</div>
									<div class="init-stage-counts">
										{#each init.stages as s (s.stage)}
											{#if s.count > 0}
												{@const sm = stageMeta(s.stage)}
												<span class="stage-count-item">
													<span class="st-swatch st-swatch-{sm.slug}" aria-hidden="true"></span>
													<strong>{s.count}</strong> {sm.label.toLowerCase()}
												</span>
											{/if}
										{/each}
									</div>
								</div>

								<div>
									{#if init.latest}
										{@const moment = init.latest.updatedAt || init.latest.milestoneDate || ''}
										{@const dateShort = formatDateShort(init.latest.milestoneDate || init.latest.updatedAt)}
										<div class="move-head">
											<span class="move-age" class:still={!init.isUnsorted && init.stateWord === 'still'}>
												Moved {formatAge(moment)}
											</span>
											{#if dateShort}
												<time datetime={dateShort}>{dateShort}</time>
											{/if}
										</div>
										<p class="move-detail">
											<span class="move-ws">
												{init.latest.primaryRepo ? `${init.latest.primaryRepo} / ` : ''}{init.latest.title}:
											</span>
											{init.latest.milestone || 'No milestone recorded yet.'}
											<SourceRef source={init.latest.milestoneSource} />
										</p>
									{:else}
										<div class="move-head"><span class="move-age still">No activity yet</span></div>
										<p class="move-detail">No milestone recorded yet.</p>
									{/if}
								</div>
							</div>

							<details
								class="group-toggle init-tree-details"
								ontoggle={(e) => openInitiative(init.id, (e.currentTarget as HTMLDetailsElement).open)}
							>
								<summary>
									Path tree ({plural(init.total, 'branch', 'branches')} · {plural(init.issueTotal, 'issue')})
								</summary>
								{#if !treeSlot || treeSlot.state === 'loading'}
									<p class="loading-note">Loading path tree...</p>
								{:else if treeSlot.state === 'error'}
									<p class="error-state" role="alert">{treeSlot.error.message}</p>
								{:else}
									<InitiativeTree tree={treeSlot.value} staleIssueDays={summary.staleIssueDays} />
								{/if}
							</details>
						</article>
					{/each}
				</div>
			</section>

			<section id="sec-repos" class="surface-panel" aria-labelledby="repos-heading">
				<div class="panel-head">
					<h2 id="repos-heading">Repositories and stage tracks</h2>
					<span class="panel-meta">
						{plural(summary.counts.repos, 'repository', 'repositories')} ·
						{plural(summary.counts.workstreams, 'workstream')} ·
						{plural(summary.counts.issues, 'issue')}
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
											{plural(repo.workstreamCount, 'workstream')} · {plural(repo.issueCount, 'issue')}
											{#if repo.unsortedIssueCount > 0}
												· {repo.unsortedIssueCount} unsorted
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
										<p class="error-state" role="alert">{cardSlot.error.message}</p>
									{:else}
										<RepoCardBody card={cardSlot.value} />
									{/if}
								</details>
							</article>
						{/each}
					</div>
				{/if}
			</section>
		</div>

		<aside id="sec-proposals" class="workspace-side" aria-label="Stale issues and proposed tracker updates">
			<section class="surface-panel" aria-labelledby="stale-heading">
				<div class="panel-head">
					<h2 id="stale-heading">Stale issues</h2>
					<span class="panel-meta">{summary.counts.staleIssues} of {summary.counts.issues}</span>
				</div>
				{#if summary.counts.staleIssues === 0}
					<p class="empty-state">No stale issues flagged.</p>
				{:else}
					<details
						class="group-toggle"
						ontoggle={(e) => openStale((e.currentTarget as HTMLDetailsElement).open)}
					>
						<summary>Show {plural(summary.counts.staleIssues, 'stale issue')}</summary>
						{#if !staleSlot || staleSlot.state === 'loading'}
							<p class="loading-note">Loading stale issues...</p>
						{:else if staleSlot.state === 'error'}
							<p class="error-state" role="alert">{staleSlot.error.message}</p>
						{:else}
							<div class="stale-reasons-grid">
								<div class="stale-stat">
									<span class="stale-stat-num">{staleSlot.value.counts.merged}</span>
									<span class="stale-stat-lbl">open, work merged</span>
								</div>
								<div class="stale-stat">
									<span class="stale-stat-num">{staleSlot.value.counts.inactive}</span>
									<span class="stale-stat-lbl">quiet {staleSlot.value.staleIssueDays}d+</span>
								</div>
								<div class="stale-stat">
									<span class="stale-stat-num">{staleSlot.value.counts.drift}</span>
									<span class="stale-stat-lbl">text no longer fits</span>
								</div>
							</div>
							<ul class="stale-quick-list">
								{#each staleSlot.value.items as iss (`${iss.repo}#${iss.number}`)}
									{@const href = safeHref(iss.href)}
									{@const label = iss.repo ? `${iss.repo}#${iss.number}` : `#${iss.number}`}
									<li class="stale-quick-item">
										{#if href}
											<a
												class="issue-num-link"
												{href}
												target={isExternalHref(href) ? '_blank' : undefined}
												rel={isExternalHref(href) ? 'noopener noreferrer' : undefined}
											>
												{label}
											</a>
										{:else}
											<span class="issue-num-plain">{label}</span>
										{/if}
										{#if iss.stale}
											<span class="stale-quick-reason">{iss.stale.reason}</span>
										{/if}
									</li>
								{/each}
							</ul>
						{/if}
					</details>
				{/if}
			</section>

			<section class="surface-panel" aria-labelledby="proposals-heading">
				<div class="panel-head">
					<h2 id="proposals-heading">Proposed tracker updates</h2>
					<span class="panel-meta">
						{plural(summary.counts.proposals, 'draft')} for {plural(summary.counts.staleIssues, 'stale issue')}
					</span>
				</div>
				<div class="readonly-banner">
					<strong>Read-only view.</strong> Nothing is posted from this page; a coordinator posts a draft only on your
					word.
				</div>
				{#if summary.counts.proposals === 0}
					<p class="empty-state">No proposed tracker updates.</p>
				{:else}
					<details
						class="group-toggle"
						ontoggle={(e) => openProposals((e.currentTarget as HTMLDetailsElement).open)}
					>
						<summary>Show {plural(summary.counts.proposals, 'draft')}</summary>
						{#if !proposalsSlot || proposalsSlot.state === 'loading'}
							<p class="loading-note">Loading proposals...</p>
						{:else if proposalsSlot.state === 'error'}
							<p class="error-state" role="alert">{proposalsSlot.error.message}</p>
						{:else}
							<ol class="proposal-list">
								{#each proposalsSlot.value.items as prop (prop.id)}
									{@const km = proposalKindMeta(prop.kind)}
									{@const href = safeHref(prop.issueHref)}
									<li class="proposal-card">
										<div class="prop-top">
											<span class="prop-kind {km.cls}">{km.label}</span>
											<span>
												<span class="mini-repo-tag">{prop.repo}</span>
												{#if href}
													<a
														class="issue-num-link"
														{href}
														target={isExternalHref(href) ? '_blank' : undefined}
														rel={isExternalHref(href) ? 'noopener noreferrer' : undefined}
													>
														#{prop.issueNumber}
													</a>
												{:else}
													<span class="issue-num-plain">#{prop.issueNumber}</span>
												{/if}
											</span>
										</div>
										<p class="prop-title">{prop.issueTitle}</p>
										<p class="prop-reason">
											Reason: {prop.staleReason}
											<SourceRef source={prop.evidence} />
										</p>
										<blockquote class="prop-draft">{prop.draftLines}</blockquote>
									</li>
								{/each}
							</ol>
						{/if}
					</details>
				{/if}
			</section>
		</aside>
	</div>
{/if}
