<script lang="ts">
	import type { ChromeActions, ChromeState, SectionsNav } from './chrome.ts';
	import { mountSlot } from './page.ts';
	import ThemeSwitch from './ThemeSwitch.svelte';

	let {
		chrome,
		sections,
		actions
	}: {
		chrome: ChromeState;
		sections: SectionsNav | null;
		actions: ChromeActions | null;
	} = $props();

	const foot = (node: HTMLElement) => mountSlot(document, 'walkr-foot', node);
</script>

<header class="cmp-bar">
	<span class="cmp-mark"><span class="walkr-root" use:foot></span>walk<span class="cmp-mark-r">r</span></span>
	{#if sections}
		<nav class="app-nav" aria-label={sections.label}>
			{#each sections.groups as group (group.label)}
				<span class="nav-group" role="group" aria-label={group.label}>
					<span class="nav-label" aria-hidden="true">{group.label}</span>
					{#each group.links as link (link.href)}
						<a href={link.href} aria-current={link.current ? 'page' : undefined}>{link.label}</a>
					{/each}
				</span>
			{/each}
			{#if sections.logout}
				<a class="logout" href={sections.logout.href}>{sections.logout.label}</a>
			{/if}
		</nav>
	{/if}
	<button
		type="button"
		id="toggleList"
		class="btn-ghost cmp-sessions-toggle"
		aria-expanded={chrome.listOpen}
		aria-controls="list"
		onclick={() => actions?.toggleList()}
	>
		Sessions
		<span class="cmp-badge cmp-badge-wait" id="waitCount" hidden={!chrome.waitCount}>{chrome.waitCount ? `${chrome.waitCount} waiting` : ''}</span>
		<span class="cmp-badge" id="newCount" hidden={!chrome.newCount}>{chrome.newCount ? `${chrome.newCount} new` : ''}</span>
	</button>
	<span class="cmp-bar-end">
		<span class="cmp-bar-group cmp-bar-step">
			<button type="button" id="newer" class="btn-ghost" title="Show the previous session in the list" disabled={!chrome.canNewer} onclick={() => actions?.step(-1)}>Previous</button>
			<button type="button" id="older" class="btn-ghost" title="Show the next session in the list" disabled={!chrome.canOlder} onclick={() => actions?.step(1)}>Next</button>
		</span>
		<span class="cmp-bar-group">
			<label>
				<span>Workflow</span>
				<select
					id="typeFilter"
					value={chrome.filterValue}
					onchange={(event) => actions?.setFilter(event.currentTarget.value)}
				>
					<option value="">All workflows</option>
					{#each chrome.workflows as wf (wf.value)}
						<option value={wf.value}>{wf.label}</option>
					{/each}
				</select>
			</label>
			<label>
				<span>Renderer</span>
				<select
					id="renderer"
					value={chrome.renderer}
					disabled={chrome.rendererDisabled}
					onchange={(event) => actions?.setRenderer(event.currentTarget.value)}
				>
					<option value="current">Current</option>
					<option value="a2ui">A2UI</option>
				</select>
			</label>
			<label>
				<span>View</span>
				<select
					id="viewMode"
					value={chrome.viewMode}
					disabled={chrome.viewModeDisabled}
					onchange={(event) => actions?.setViewMode(event.currentTarget.value)}
				>
					{#each chrome.viewModes as mode (mode.value)}
						<option value={mode.value}>{mode.label}</option>
					{/each}
				</select>
			</label>
			<button
				type="button"
				id="showAll"
				class="btn-ghost"
				aria-controls={chrome.showAllControls}
				hidden={!chrome.showAllVisible}
				onclick={() => actions?.showAll()}
			>Show all</button>
			<button
				type="button"
				id="pickrToggle"
				class="btn-ghost cmp-pickr-toggle"
				aria-pressed={chrome.pickrOn}
				hidden={!chrome.pickrVisible}
				disabled={chrome.pickrDisabled}
				onclick={() => actions?.togglePickr()}
			>{chrome.pickrOn ? 'Pickr on' : 'Pickr off'}</button>
		</span>
		<span class="cmp-bar-group">
			<ThemeSwitch onchange={() => actions?.onThemeChange()} />
		</span>
	</span>
</header>
