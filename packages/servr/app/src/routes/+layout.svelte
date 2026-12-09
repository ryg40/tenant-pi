<script lang="ts">
	import { page } from '$app/state';
	import ThemeSwitch from '../lib/ThemeSwitch.svelte';
	import {
		BAND_COUNTS_MS,
		getBandCounts,
		isChatPath,
		sectionBadge,
		sectionGroups,
		sectionLinks,
		type BandCounts
	} from '../lib/client/shell.ts';
	import '../lib/app.css';

	let { data, children } = $props();

	// The list of sections comes from shell.ts; the session answer names the sections of the app (`appPages`).
	const links = $derived(sectionLinks(data.session.ok ? data.session.value.appPages : null, page.url.pathname));
	const groups = $derived(sectionGroups(links));
	const current = $derived(links.find((link) => link.current && link.soft));
	// A Chatr page keeps the band of the classic Chatr page: no theme list (Chatr has its own theme controller), hidden
	// on a phone and in the installed app (chat-desktop-band), and none on the serve host (the server writes the meta
	// servr-band in the head of that host).
	const chat = $derived(isChatPath(page.url.pathname));
	const noBand = document.querySelector('meta[name="servr-band"][content="none"]') !== null;

	// The count badges of the links (sectionBadge): read on load, every BAND_COUNTS_MS while the page is visible and at
	// once when it is shown again. A failed read shows no badge.
	let counts = $state<BandCounts | null>(null);
	$effect(() => {
		if (!data.session.ok || (chat && noBand)) {
			counts = null;
			return;
		}
		let alive = true;
		let busy = false;
		const read = async () => {
			if (busy || document.hidden) return;
			busy = true;
			const result = await getBandCounts();
			if (alive) counts = result.ok ? result.value : null;
			busy = false;
		};
		const shown = () => {
			if (!document.hidden) void read();
		};
		void read();
		const timer = setInterval(read, BAND_COUNTS_MS);
		document.addEventListener('visibilitychange', shown);
		return () => {
			alive = false;
			clearInterval(timer);
			document.removeEventListener('visibilitychange', shown);
		};
	});
</script>

{#if !(chat && noBand)}
	<header class={chat ? 'band chat-desktop-band' : 'band'}>
		<a class="mark" href="/" data-sveltekit-reload>serv<span class="mark-r">r</span></a>
		<nav class="app-nav" aria-label="Sections">
			{#each groups as group (group.name)}
				<span class="nav-group" role="group" aria-label={group.name}>
					<span class="nav-label" aria-hidden="true">{group.name}</span>
					{#each group.links as item (item.id)}
						{@const badge = sectionBadge(item.id, counts)}
						{#if item.soft}
							<a href={item.href} aria-current={item.current ? 'page' : undefined}
								>{item.label}{#if badge}<span class="nav-count" role="img" aria-label={badge.label}>{badge.count}</span
									>{/if}</a
							>
						{:else}
							<a href={item.href} data-sveltekit-reload
								>{item.label}{#if badge}<span class="nav-count" role="img" aria-label={badge.label}>{badge.count}</span
									>{/if}</a
							>
						{/if}
					{/each}
				</span>
			{/each}
		</nav>
		{#if current}
			<span class="page-name">{current.label}</span>
		{/if}
		<span class="band-end">
			<span class="login-state">
				{#if data.session.ok}
					Signed in as {data.session.value.user}
				{:else if data.session.error.kind === 'login'}
					<a href="/login" data-sveltekit-reload>Log in</a>
				{:else}
					<span class="fail">Session unavailable</span>
				{/if}
			</span>
			{#if !chat}
				<ThemeSwitch />
			{/if}
			{#if data.session.ok}
				<a class="logout" href="/logout" data-sveltekit-reload>Log out</a>
			{/if}
		</span>
	</header>
{/if}

{#if chat}
	{@render children()}
{:else}
	<div class="shell-main">
		{@render children()}
	</div>
{/if}
