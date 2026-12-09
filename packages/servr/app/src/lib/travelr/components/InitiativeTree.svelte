<script lang="ts">
	import type { TravelrInitiativeTree } from '../../client/travelr.ts';
	import { isExternalHref, safeHref, stageMeta } from '../format.ts';

	let { tree, staleIssueDays = 14 }: { tree: TravelrInitiativeTree; staleIssueDays?: number } = $props();
</script>

{#if tree.workstreams.length === 0}
	<p class="empty-state">No workstreams assigned yet.</p>
{:else}
	<ul class="tree-ws-list" aria-label="Path tree for {tree.initiative.name}">
		{#each tree.workstreams as ws (ws.id)}
			{@const meta = stageMeta(ws.stage)}
			{@const isDim = ws.stage === 'parked' || ws.stage === 'dropped'}
			{@const multi = ws.repos.length > 1}
			<li class="tree-ws-branch" class:is-dim={isDim}>
				<div class="tree-ws-meta">
					<span class="tree-stage-pill stage-{meta.slug}">{meta.label}</span>
					{#each ws.repos as repo (repo)}
						<a class="mini-repo-tag" href="/travelr/repos/{encodeURIComponent(repo)}">{repo}</a>
					{/each}
					{#if ws.stageNote}
						<span class="stage-note-pill">{ws.stageNote}</span>
					{/if}
				</div>
				<div class="tree-ws-name">
					{#if ws.primaryRepo}
						<a href="/travelr/repos/{encodeURIComponent(ws.primaryRepo)}">{ws.title}</a>
					{:else}
						{ws.title}
					{/if}
				</div>
				{#if ws.issues.length > 0}
					<ul class="tree-issue-list" aria-label="Issues for {ws.title}">
						{#each ws.issues as iss (`${iss.repo}#${iss.number}`)}
							{@const href = safeHref(iss.href)}
							<li class="tree-issue-leaf" class:is-closed={iss.state === 'closed'}>
								{#if multi && iss.repo}
									<span class="mini-repo-tag">{iss.repo}</span>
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
								<span>{iss.title}</span>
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
										<span class="tree-stale-tag reason-inactive">
											Stale: {iss.stale.days ?? staleIssueDays}d quiet
										</span>
									{/if}
								{/if}
							</li>
						{/each}
					</ul>
				{:else}
					<p class="empty-state">no issue</p>
				{/if}
			</li>
		{/each}
	</ul>
{/if}
