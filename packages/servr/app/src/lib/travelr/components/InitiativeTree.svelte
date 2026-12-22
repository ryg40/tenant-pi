<script lang="ts">
	import type { TravelrInitiativeTree, TravelrIssue, TravelrWorkstream } from '../../client/travelr.ts';
	import { isExternalHref, plural, safeHref, stageMeta } from '../format.ts';

	let { tree, staleIssueDays = 14 }: { tree: TravelrInitiativeTree; staleIssueDays?: number } = $props();
	const init = $derived(tree.initiative);
</script>

{#snippet issueBranch(iss: TravelrIssue, multi: boolean)}
	{@const href = safeHref(iss.href)}
	<li class="tree-issue-branch">
		<span class="tree-issue-gutter" aria-hidden="true"></span>
		<div class="tree-issue-slot">
			<div
				class="tree-issue-leaf"
				class:is-closed={iss.state === 'closed'}
				class:is-stale={iss.stale?.kind === 'inactive'}
				class:is-stale-merged={iss.stale?.kind === 'merged'}
				class:is-stale-drift={iss.stale?.kind === 'drift'}
			>
				<span class="issue-dot {iss.state}" title="Issue {iss.state}" aria-hidden="true"></span>
				{#if multi && iss.repo}
					<span class="tree-issue-repo">{iss.repo}</span>
				{/if}
				{#if href}
					<a
						class="issue-num-link"
						{href}
						target={isExternalHref(href) ? '_blank' : undefined}
						rel={isExternalHref(href) ? 'noopener noreferrer' : undefined}
					>
						#{iss.number}
					</a>
				{:else}
					<span class="issue-num-plain">#{iss.number}</span>
				{/if}
				<span class="tree-issue-title">{iss.title}</span>
				{#if iss.state === 'closed'}
					<span class="issue-state-pill closed">closed</span>
				{/if}
				{#if iss.proposedLink}
					<span class="proposed-link-tag">proposed link</span>
				{/if}
				{#if iss.stale}
					{#if iss.stale.kind === 'merged'}
						<span class="tree-stale-tag reason-merged">Stale: merged</span>
					{:else if iss.stale.kind === 'drift'}
						<span class="tree-stale-tag reason-drift">Stale: text drift</span>
					{:else}
						<span class="tree-stale-tag reason-inactive">Stale: {iss.stale.days ?? staleIssueDays}d quiet</span>
					{/if}
				{/if}
			</div>
		</div>
	</li>
{/snippet}

{#snippet workstreamBranch(ws: TravelrWorkstream)}
	{@const meta = stageMeta(ws.stage)}
	{@const multi = ws.repos.length > 1}
	<li class="tree-ws-branch" class:is-dim={ws.stage === 'parked' || ws.stage === 'dropped'} data-stage={ws.stage}>
		<span class="tree-ws-gutter" aria-hidden="true"></span>
		<div class="tree-ws-body">
			<div class="tree-ws-node">
				<div class="tree-ws-meta">
					<span class="tree-stage-pill stage-{meta.slug}">{meta.label}</span>
					{#each ws.repos as repo (repo)}
						<a class="tree-repo-tag" class:is-cross={multi} href="/travelr/repos/{encodeURIComponent(repo)}">{repo}</a>
					{/each}
					{#if ws.stageNote}
						<span class="stage-note-pill">{ws.stageNote}</span>
					{/if}
				</div>
				{#if ws.primaryRepo}
					<a class="tree-ws-name" href="/travelr/repos/{encodeURIComponent(ws.primaryRepo)}">{ws.title}</a>
				{:else}
					<span class="tree-ws-name is-plain">{ws.title}</span>
				{/if}
			</div>
			<span class="tree-issue-stub" class:is-empty={ws.issues.length === 0} aria-hidden="true"></span>
			{#if ws.issues.length > 0}
				<ul class="tree-issue-list" aria-label="Issues for {ws.title}">
					{#each ws.issues as iss (`${iss.repo}#${iss.number}`)}
						{@render issueBranch(iss, multi)}
					{/each}
				</ul>
			{:else}
				<span class="tree-no-issue">no issue</span>
			{/if}
		</div>
	</li>
{/snippet}

<div
	class="init-tree-band"
	data-color={init.color}
	class:is-still={init.stateWord === 'still'}
	class:is-unsorted={init.isUnsorted}
>
	{#if tree.workstreams.length === 0}
		<p class="tree-empty">No workstreams assigned yet.</p>
	{:else}
		<div class="tree-band-head">
			<span class="tree-band-title">Paths pursued (initiative -&gt; workstream -&gt; issue)</span>
			<span>
				{plural(init.total, 'branch', 'branches')} · {plural(init.issueTotal, 'issue')}
				{#if init.staleTotal} · {init.staleTotal} stale{/if}
				{#if init.dimTotal} · {init.dimTotal} parked or dropped{/if}
			</span>
		</div>
		<div class="branch-tree" role="group" aria-label="Path tree for {init.name}">
			<div class="tree-root-box">
				<span class="tree-root-label">{init.name}</span>
				<span class="tree-root-sub">
					{init.activeTotal} active
					{#if init.dimTotal} · {init.dimTotal} dim{/if}
				</span>
			</div>
			<span class="tree-root-stub" aria-hidden="true"></span>
			<ul class="tree-ws-list">
				{#each tree.workstreams as ws (ws.id)}
					{@render workstreamBranch(ws)}
				{/each}
			</ul>
		</div>
	{/if}
</div>
